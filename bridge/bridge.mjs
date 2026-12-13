// Connects Discord to lurker. Holds no logic of its own: it reads commands and writes events as JSON lines.
// Started by `python -m lurker`, which passes DISCORD_TOKEN.
import { createInterface } from "node:readline";
import { Readable } from "node:stream";
import { Client, Events, GatewayIntentBits } from "discord.js";
import {
  AudioPlayerStatus, EndBehaviorType, StreamType, VoiceConnectionStatus,
  createAudioPlayer, createAudioResource, entersState, joinVoiceChannel,
} from "@discordjs/voice";
import prism from "prism-media";

const SILENCE_MS = Number(process.env.SILENCE_MS ?? 700);
const MIN_SPEECH_S = 0.3;
const emit = (type, data = {}) => process.stdout.write(JSON.stringify({ type, ...data }) + "\n");
const warn = (what, e) => console.error(`bridge: ${what}: ${e?.message ?? e}`);

const client = new Client({
  intents: [GatewayIntentBits.Guilds, GatewayIntentBits.GuildVoiceStates, GatewayIntentBits.GuildMessages],
});
let call = null; // { connection, player, queue, active, channel }

// 48 kHz stereo s16le -> 16 kHz mono s16le, averaging each group of 3 frames
function downsample(pcm) {
  const n = Math.floor(pcm.length / 12);
  const out = Buffer.alloc(n * 2);
  for (let i = 0; i < n; i++) {
    let sum = 0;
    for (let j = 0; j < 6; j++) sum += pcm.readInt16LE(i * 12 + j * 2);
    out.writeInt16LE(Math.round(sum / 6), i * 2);
  }
  return out;
}

function listen(c, userId, name) {
  if (c.active.has(userId)) return;
  c.active.add(userId);
  const started = Date.now() / 1000;
  const chunks = [];
  const opus = c.connection.receiver.subscribe(userId, {
    end: { behavior: EndBehaviorType.AfterSilence, duration: SILENCE_MS },
  });
  const decoder = new prism.opus.Decoder({ rate: 48000, channels: 2, frameSize: 960 });
  let finished = false;
  const finish = (err) => {
    if (finished) return;
    finished = true;
    c.active.delete(userId);
    if (err) warn("audio", err);
    const pcm = downsample(Buffer.concat(chunks));
    if (c === call && pcm.length >= 16000 * 2 * MIN_SPEECH_S)
      emit("speech", { userId, name, started, pcm: pcm.toString("base64") });
  };
  decoder.on("data", (d) => chunks.push(d)).once("end", () => finish()).once("error", finish);
  opus.once("error", finish);
  opus.pipe(decoder);
}

function playNext(c) {
  if (c.player.state.status !== AudioPlayerStatus.Idle || !c.queue.length) return;
  const pcm = c.queue.shift();
  c.player.play(createAudioResource(Readable.from([pcm], { objectMode: false }), { inputType: StreamType.Raw }));
}

function leave() {
  if (!call) return;
  const c = call;
  call = null;
  c.player.stop(true);
  if (c.connection.state.status !== VoiceConnectionStatus.Destroyed) c.connection.destroy();
  emit("left");
}

const commands = {
  async join({ guildId, userId }) {
    const guild = client.guilds.cache.get(guildId);
    const channel = guild?.voiceStates.cache.get(userId)?.channel;
    if (!channel) return emit("join_failed", { reason: "Join a voice channel first, then mention me with `join`." });
    leave();
    const connection = joinVoiceChannel({
      channelId: channel.id, guildId, adapterCreator: guild.voiceAdapterCreator, selfDeaf: false, selfMute: false,
    });
    const player = createAudioPlayer();
    const c = { connection, player, queue: [], active: new Set(), channel };
    call = c;
    player.on("error", (e) => warn("player", e));
    player.on(AudioPlayerStatus.Idle, () => playNext(c));
    connection.on("error", (e) => warn("voice", e));
    connection.subscribe(player);
    try {
      await entersState(connection, VoiceConnectionStatus.Ready, 20_000);
    } catch {
      if (c === call) leave();
      return emit("join_failed", { reason: "I couldn't connect to the voice channel." });
    }
    connection.on(VoiceConnectionStatus.Disconnected, async () => {
      // a channel move reconnects by itself; a kick doesn't
      try { await entersState(connection, VoiceConnectionStatus.Connecting, 5_000); }
      catch { if (c === call) leave(); }
    });
    connection.receiver.speaking.on("start", (id) => {
      const member = guild.members.cache.get(id);
      if (!member?.user.bot) listen(c, id, member?.displayName ?? "someone");
    });
    emit("joined", { channel: channel.name });
  },
  leave,
  play({ pcm }) {
    if (!call) return;
    call.queue.push(Buffer.from(pcm, "base64"));
    playNext(call);
  },
  stop_audio() {
    if (!call) return;
    call.queue = [];
    call.player.stop(true);
  },
  async typing({ channelId }) { await client.channels.cache.get(channelId)?.sendTyping(); },
  async send({ channelId, text, replyTo }) {
    await client.channels.cache.get(channelId)?.send({
      content: text, allowedMentions: { parse: [] },
      ...(replyTo && { reply: { messageReference: replyTo, failIfNotExists: false } }),
    });
  },
};

// whoever created the bot in the Developer Portal
async function ownerId(c) {
  const { owner } = await c.application.fetch();
  return owner?.ownerId ?? owner?.id ?? null; // a team, or a user
}

client.once(Events.ClientReady, async (c) => emit("ready", {
  owner: await ownerId(c),
  user: c.user.username,
  guilds: c.guilds.cache.map((g) => ({ id: g.id, name: g.name })),
  invite: `https://discord.com/oauth2/authorize?client_id=${c.user.id}&scope=bot&permissions=3214336`,
}));
client.on(Events.GuildCreate, (g) => emit("guild", { id: g.id, name: g.name }));
client.on(Events.Error, (e) => warn("client", e));
client.on(Events.VoiceStateUpdate, () => {
  if (!call) return;
  const id = call.connection.joinConfig.channelId;
  const members = client.channels.cache.get(id)?.members;
  if (members && members.has(client.user.id) && !members.some((m) => !m.user.bot)) leave(); // everyone left
});
client.on(Events.MessageCreate, (m) => {
  if (m.author.bot || !m.inGuild() || !m.mentions.users.has(client.user.id)) return;
  emit("chat", {
    guildId: m.guildId, channelId: m.channelId, messageId: m.id, userId: m.author.id,
    name: m.member?.displayName ?? m.author.username, text: m.content.replace(/<@[!&]?\d+>/g, "").trim(),
  });
});

const quit = () => { leave(); client.destroy(); process.exit(0); };
createInterface({ input: process.stdin }).on("line", async (line) => {
  const msg = JSON.parse(line);
  try { await commands[msg.cmd](msg); } catch (e) { warn(msg.cmd, e); }
}).on("close", quit); // lurker stopped
process.on("SIGINT", () => {}); // Ctrl+C reaches us too; let lurker shut us down
process.on("SIGTERM", quit);

try { await client.login(process.env.DISCORD_TOKEN); }
catch (e) { warn("login", e); process.exit(1); }
