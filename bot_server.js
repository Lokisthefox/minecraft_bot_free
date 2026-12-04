'use strict';

const mineflayer = require('mineflayer');
const pathfinderPkg = require('mineflayer-pathfinder');
const pathfinder = pathfinderPkg.pathfinder;
const Movements = pathfinderPkg.Movements;
const { GoalFollow } = pathfinderPkg.goals;
const collectBlock = require('mineflayer-collectblock').plugin;
const mcDataLoader = require('minecraft-data');
const { Vec3 } = require('vec3');

let bot = null;
let _lastActivity = 0;

// ---------- КЭШИ ----------
let _mcDataCache = null;
const STATUS_SLOW_MS = 5000;

// ---------- СОСТОЯНИЕ COLLECTBLOCK ----------
let collectActive = false;
let collectCancelled = false;
let _pathfinderReady = false;

const DIFF_NUM = ['peaceful', 'easy', 'normal', 'hard'];

// ---------- I/O ----------
function send(obj) {
  try { process.stdout.write(JSON.stringify(obj) + '\n'); } catch (e) {}
}
function sendEvent(event, data) { send({ event, data: data || {} }); }
function sendResponse(id, result, error) {
  send({ response: id, result: result ?? null, error: error || null });
}
function log(level, message) { sendEvent('log', { level, message }); }
function markActivity() { _lastActivity = Date.now(); }

// ---------- ЛИМИТЫ ВХОДНЫХ ДАННЫХ ----------
// Значения приходят из Python; защищаемся от опечаток и лавины команд.
const LIMITS = {
  chat: 256,          // лимит чата в ванильном Minecraft
  names: 32,
  positions: 256,
  radius: 64,
  count: 64,
  timeout: 300,
  maxDist: 32,
  followDistance: 16,
  line: 256 * 1024,   // максимальная длина JSON-строки от Python
  links: 32,          // максимум ссылок из одного сообщения
  linkLength: 1024,   // максимум символов в одной ссылке
  messageText: 4096,  // максимум текста системного сообщения
};

function clampNumber(value, def, min, max) {
  const n = Number(value);
  if (!Number.isFinite(n)) return def;
  return Math.min(max, Math.max(min, n));
}

function clampInt(value, def, min, max) {
  return Math.trunc(clampNumber(value, def, min, max));
}

function limitList(list, max) {
  return Array.isArray(list) ? list.slice(0, max) : [];
}

function validPos(pos) {
  return !!pos
    && Number.isFinite(Number(pos.x))
    && Number.isFinite(Number(pos.y))
    && Number.isFinite(Number(pos.z));
}

// Собрать URL из clickEvent (open_url) в компонентах сообщения.
// В чат-компонентах ссылка часто скрыта за текстом «нажмите здесь»,
// поэтому одного messagestr недостаточно.
function collectClickUrls(node, out = new Set(), depth = 0, seen = new Set()) {
  if (!node || typeof node !== 'object' || depth > 16 || seen.has(node)) {
    return out;
  }
  if (out.size >= LIMITS.links) return out;
  seen.add(node);

  // Исходный JSON Minecraft использует clickEvent.value, а
  // minecraft-protocol отдаёт разобранный компонент в snake_case:
  // click_event.url. Поддерживаем оба варианта.
  for (const click of [node.clickEvent, node.click_event]) {
    if (!click || typeof click !== 'object') continue;
    if (click.action && click.action !== 'open_url') continue;
    const raw = typeof click.value === 'string' ? click.value : click.url;
    if (typeof raw !== 'string') continue;
    const url = raw.trim();
    if (/^https?:\/\//i.test(url) && out.size < LIMITS.links) {
      out.add(url.slice(0, LIMITS.linkLength));
    }
  }

  for (const key of Object.keys(node)) {
    if (key === 'clickEvent' || key === 'click_event') continue;
    const value = node[key];
    if (value && typeof value === 'object') {
      collectClickUrls(value, out, depth + 1, seen);
    }
  }
  return out;
}

function requireBot() {
  if (!bot) throw new Error('not connected');
  return bot;
}

// ---------- helpers ----------
function toVec(pos) {
  return new Vec3(Number(pos.x), Number(pos.y), Number(pos.z));
}

function toPlainPos(pos) {
  if (!pos) return null;
  return { x: pos.x, y: pos.y, z: pos.z };
}

function safeNumber(v) {
  return (typeof v === 'number' && isFinite(v)) ? v : null;
}

function getMcData() {
  if (!bot) return null;
  if (_mcDataCache && _mcDataCache.version === bot.version) {
    return _mcDataCache.data;
  }
  try {
    const data = mcDataLoader(bot.version);
    _mcDataCache = { version: bot.version, data };
    return data;
  } catch (e) { return null; }
}

function resolveBlockIds(names) {
  const mcData = getMcData();
  if (!mcData) return [];
  const ids = [];
  for (const name of names || []) {
    if (!name) continue;
    const def = mcData.blocksByName[name];
    if (def && !ids.includes(def.id)) ids.push(def.id);
  }
  return ids;
}

function readDifficulty() {
  if (!bot || !bot.game) return null;
  let d = bot.game.difficulty;
  if (d == null && bot.game.world && bot.game.world.difficulty != null) {
    d = bot.game.world.difficulty;
  }
  if (d == null) {
    try { d = bot.difficulty; } catch (e) {}
  }
  if (d == null) return null;
  if (typeof d === 'number') return DIFF_NUM[d] || String(d);
  const s = String(d).toLowerCase();
  if (DIFF_NUM.includes(s)) return s;
  return null;
}

function readGameMode() {
  try { return (bot.game && bot.game.gameMode) || null; } catch (e) { return null; }
}

function readWorldDifficultyFromRegistry() {
  try {
    if (bot.registry && bot.registry.game) {
      return bot.registry.game.difficulty;
    }
  } catch (e) {}
  return null;
}

function releaseControls() {
  if (!bot) return;
  for (const c of ['forward', 'back', 'left', 'right', 'sprint', 'jump', 'sneak']) {
    try { bot.setControlState(c, false); } catch (e) {}
  }
}

function resetBotState() {
  bot = null;
  _mcDataCache = null;
  collectActive = false;
  collectCancelled = true;
  _lastActivity = 0;
  _pathfinderReady = false;
}

// Полный «разрыв»: забываем бота и снимаем слушатели, чтобы события
// уже отброшенного экземпляра не влияли на следующий коннект.
function dropBot() {
  const old = bot;
  resetBotState();
  if (!old) return;
  try { old.removeAllListeners(); } catch (e) {}
  try { if (old.pathfinder) old.pathfinder.stop(); } catch (e) {}
  try { if (old.collectBlock) old.collectBlock.cancelTask(); } catch (e) {}
}

// ---------- СТАТУС ----------
function buildFastStatus() {
  if (!bot) return { connected: false };
  let position = null;
  if (bot.entity && bot.entity.position) {
    position = toPlainPos(bot.entity.position);
  }
  const players = {};
  try {
    for (const name of Object.keys(bot.players || {})) {
      const pl = bot.players[name];
      let pp = null;
      if (pl.entity && pl.entity.position) {
        pp = toPlainPos(pl.entity.position);
      }
      players[name] = { ping: pl.ping, has_entity: !!pl.entity, position: pp };
    }
  } catch (e) {}

  let df = readDifficulty();
  if (df == null) df = readWorldDifficultyFromRegistry();

  return {
    connected: true,
    username: bot.username,
    version: bot.version,
    health: safeNumber(bot.health),
    food: safeNumber(bot.food),
    food_saturation: safeNumber(bot.foodSaturation),
    game_mode: readGameMode(),
    difficulty: df,
    position,
    players,
  };
}

function buildSlowStatus() {
  if (!bot) return { inventory: {}, empty_slots: 0 };
  const inv = {};
  try {
    for (const item of bot.inventory.items()) {
      if (!item || !item.name) continue;
      inv[item.name] = (inv[item.name] || 0) + item.count;
    }
  } catch (e) {}
  let emptySlots = 0;
  try { emptySlots = bot.inventory.emptySlotCount(); } catch (e) {}
  return { inventory: inv, empty_slots: emptySlots };
}

function buildStatus() {
  if (!bot) return { connected: false };
  return { ...buildFastStatus(), ...buildSlowStatus() };
}

// ---------- БАЗОВЫЕ КОМАНДЫ ----------
async function cmd_connect(p) {
  if (bot) throw new Error('already connected');

  const host = typeof p.host === 'string' ? p.host.trim() : '';
  const username = typeof p.username === 'string' ? p.username.trim() : '';
  if (!host || !username) throw new Error('host and username required');
  const port = Number(p.port);
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error('bad port');
  }

  const self = mineflayer.createBot({
    host,
    port,
    username,
    auth: p.auth || 'offline',
    version: p.version || false,
    skipValidation: true,
    keepAlive: true,
    checkTimeoutInterval: 90000,
    hideErrors: false,
  });
  bot = self;

  try {
    self.loadPlugin(pathfinder);
    self.loadPlugin(collectBlock);
  } catch (e) {
    // Плагин не загрузился — не оставляем «занятого» бота.
    dropBot();
    throw e;
  }

  // Обработчики привязаны к конкретному экземпляру: события уже
  // отброшенного бота не должны влиять на новый коннект.
  const on = (event, handler) => self.on(event, (...args) => {
    if (bot !== self) return;
    handler(...args);
  });

  // Вход в play-состояние. На серверах с капчей spawn может не прийти,
  // пока человек не пройдёт проверку, но соединение уже установлено.
  on('login', () => sendEvent('login', {
    version: self.version,
    username: self.username,
  }));

  self.once('spawn', () => {
    if (bot !== self) return;
    try {
      const mcData = getMcData();
      if (!mcData) throw new Error('no mcData');
      const moves = new Movements(self, mcData);
      Object.assign(moves, {
        canDig: false, digCost: 1, placeCost: 1,
        allow1by1towers: true, allowParkour: true, allowParkourPlace: true,
        allowSprinting: true, allowFreeMotion: true,
        maxDropDown: 8, canOpenDoors: true, canOpenFences: true,
        liquidCost: -1, thinkTimeout: 5000, tickTimeout: 30000,
      });
      const scaffold = ['dirt', 'cobblestone', 'netherrack', 'stone',
                        'oak_planks', 'sand', 'gravel']
        .map(n => mcData.blocksByName[n]).filter(Boolean);
      if (scaffold.length > 0) moves.scafoldingBlocks = scaffold;
      self.pathfinder.setMovements(moves);
      _pathfinderReady = true;
      log('info', `movements ok (scaffold=${scaffold.length})`);
    } catch (e) {
      _pathfinderReady = false;
      log('warn', `movements: ${e.message}`);
    }
    _mcDataCache = null;
    collectActive = false;
    collectCancelled = false;

    const gm = readGameMode();
    const df = readDifficulty() || 'unknown';
    if (gm === 'creative' || gm === 'spectator') {
      log('warn', `ВНИМАНИЕ: game_mode=${gm} — голод НЕ уменьшается!`);
    }
    if (df === 'peaceful') {
      log('warn', `ВНИМАНИЕ: difficulty=peaceful — голод НЕ уменьшается!`);
      log('warn', `          Измените на сервере: Options → Difficulty → Normal`);
    }

    sendEvent('spawn', {
      version: self.version,
      username: self.username,
      game_mode: gm,
      difficulty: df,
      pathfinder_ready: _pathfinderReady,
    });
  });

  on('game', () => {
    try {
      const df = readDifficulty();
      if (df) {
        sendEvent('log', { level: 'info', message: `difficulty=${df}` });
      }
    } catch (e) {}
  });

  on('end', (r) => {
    sendEvent('end', { reason: String(r) });
    dropBot();
  });
  on('kicked', (r) => {
    sendEvent('kicked', { reason: String(r) });
    dropBot();
  });
  on('error', (e) => sendEvent('error', { error: String(e) }));
  on('death', () => sendEvent('death', {}));
  on('chat', (u, m) => sendEvent('chat', { username: u, message: m }));
  // Системные сообщения (в т.ч. ссылки на капчу) не попадают в 'chat':
  // он строится по legacy-шаблону «Игрок: текст». Передаём их отдельно,
  // вместе со ссылками из clickEvent. Позиция 'chat' уже обработана выше.
  on('messagestr', (text, position, jsonMsg) => {
    if (position === 'chat') return;
    const plain = String(text || '');
    let links = [];
    try {
      const json = jsonMsg && jsonMsg.json ? jsonMsg.json : jsonMsg;
      links = Array.from(collectClickUrls(json));
    } catch (e) {}
    // Сервер шлёт пустые системные строки — незачем гонять их в Python.
    if (!plain.trim() && links.length === 0) return;
    sendEvent('message', {
      text: plain.slice(0, LIMITS.messageText),
      position: String(position || ''),
      links,
    });
  });
  on('playerJoined', (pl) => sendEvent('player_join', { username: pl.username }));
  on('playerLeft', (pl) => sendEvent('player_leave', { username: pl.username }));

  return { ok: true };
}

async function cmd_disconnect() {
  if (!bot) return { ok: true };
  const old = bot;
  // Снимаем слушатели до quit(): штатный дисконнект не должен
  // выглядеть как аварийный end.
  dropBot();
  try { old.quit(); } catch (e) {}
  return { ok: true };
}

async function cmd_chat(p) {
  const self = requireBot();
  const message = typeof p.message === 'string' ? p.message : '';
  if (!message) throw new Error('empty message');
  if (message.length > LIMITS.chat) throw new Error('message too long');
  self.chat(message);
  return { ok: true };
}

async function cmd_status() {
  if (!bot) return { connected: false };
  return buildStatus();
}

async function cmd_game_info() {
  if (!bot) return { connected: false };
  let df = readDifficulty();
  if (df == null) df = readWorldDifficultyFromRegistry();
  return {
    connected: true,
    game_mode: readGameMode(),
    difficulty: df,
    hardcore: !!(bot.game && bot.game.hardcore),
    health: safeNumber(bot.health),
    food: safeNumber(bot.food),
    food_saturation: safeNumber(bot.foodSaturation),
    food_exhaustion: safeNumber(bot.foodExhaustion),
  };
}

async function cmd_get_player_distance(p) {
  const self = bot;
  if (!self || !self.entity) return { distance: null };
  const username = typeof p.username === 'string' ? p.username : '';
  if (!username) return { distance: null };
  const player = (self.players || {})[username];
  if (!player || !player.entity) return { distance: null };
  return { distance: self.entity.position.distanceTo(player.entity.position) };
}

async function cmd_respawn() {
  const self = requireBot();
  self.respawn();
  return { ok: true };
}

async function cmd_jump() {
  const self = bot;
  if (!self) return { ok: false };
  try {
    self.setControlState('jump', true);
    await new Promise(r => setTimeout(r, 200));
    return { ok: true };
  } catch (e) {
    return { ok: false };
  } finally {
    // Кнопку отпускаем всегда, даже если бот умер во время прыжка.
    try { self.setControlState('jump', false); } catch (e) {}
  }
}

async function cmd_equip(p) {
  const self = bot;
  if (!self) return { ok: false };
  const name = typeof p.name === 'string' ? p.name : '';
  if (!name) return { ok: false };
  let item;
  try {
    item = self.inventory.items().find(i => i.name === name);
  } catch (e) {
    return { ok: false };
  }
  if (!item) return { ok: false };
  try { await self.equip(item, 'hand'); return { ok: true }; }
  catch (e) { return { ok: false, error: e.message }; }
}

async function cmd_consume() {
  const self = bot;
  if (!self) return { ok: false };
  try {
    await self.consume();
    try { sendEvent('inventory_status', buildSlowStatus()); } catch (e) {}
    return { ok: true };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

// ---------- УНИВЕРСАЛЬНЫЕ ПРИМИТИВЫ ----------
async function cmd_find_blocks(p) {
  const self = requireBot();
  markActivity();
  const names = limitList(p.names, LIMITS.names).filter(Boolean);
  const radius = clampInt(p.radius, 32, 1, LIMITS.radius);
  const count = clampInt(p.count, 32, 1, LIMITS.count);
  if (names.length === 0) return [];
  const ids = resolveBlockIds(names);
  if (ids.length === 0) return [];
  const positions = self.findBlocks({
    matching: ids,
    maxDistance: radius,
    count,
  });
  return positions.map(pos => toPlainPos(pos));
}

async function cmd_blocks_at(p) {
  const self = requireBot();
  const positions = limitList(p.positions, LIMITS.positions).filter(validPos);
  return positions.map(pos => {
    try {
      const block = self.blockAt(toVec(pos));
      return block ? block.name : 'unknown';
    } catch (e) {
      return 'unknown';
    }
  });
}

async function cmd_collect_blocks(p) {
  const self = requireBot();
  markActivity();

  // Один collect за раз: параллельный вызов перетирает цель pathfinder.
  if (collectActive) {
    return {
      ok: false, requested: 0, found: 0, broken: 0, reason: 'busy',
    };
  }

  const positions = limitList(p.positions, LIMITS.positions).filter(validPos);
  const timeoutSec = clampNumber(p.timeout, 60, 1, LIMITS.timeout);

  const blocks = [];
  for (const pos of positions) {
    try {
      const block = self.blockAt(toVec(pos));
      if (block && block.name !== 'air' && block.name !== 'cave_air') {
        blocks.push(block);
      }
    } catch (e) {}
  }

  const result = {
    ok: true,
    requested: positions.length,
    found: blocks.length,
    broken: 0,
    reason: '',
  };

  if (blocks.length === 0) {
    result.reason = 'no_blocks';
    return result;
  }

  collectCancelled = false;
  collectActive = true;

  let timer = null;
  try {
    const timeoutPromise = new Promise((_, reject) => {
      timer = setTimeout(
        () => reject(new Error('collect_timeout')),
        timeoutSec * 1000,
      );
    });
    await Promise.race([
      self.collectBlock.collect(blocks, { ignoreNoPath: true }),
      timeoutPromise,
    ]);
  } catch (e) {
    result.ok = false;
    if (collectCancelled) {
      result.reason = 'cancelled';
    } else if (e && e.message === 'collect_timeout') {
      result.reason = 'timeout';
    } else {
      result.reason = 'error';
    }
    result.error = String(e && e.message ? e.message : e);
    try { self.collectBlock.cancelTask(); } catch (err) {}
  } finally {
    if (timer) clearTimeout(timer);
    collectActive = false;
  }

  // cancelTask() иногда завершает collect() успешно, а не ошибкой:
  // отменённую рубку нельзя выдавать за успешную.
  if (collectCancelled) {
    result.ok = false;
    result.reason = 'cancelled';
  }

  for (const block of blocks) {
    try {
      const current = self.blockAt(block.position);
      if (!current || current.name === 'air' || current.name === 'cave_air') {
        result.broken++;
      }
    } catch (e) {}
  }

  try { sendEvent('inventory_status', buildSlowStatus()); } catch (e) {}
  return result;
}

async function cmd_stop_collect() {
  collectCancelled = true;
  if (bot && bot.collectBlock) {
    try { bot.collectBlock.cancelTask(); } catch (e) {}
  }
  releaseControls();
  return { ok: true, active: collectActive };
}

async function cmd_toss_items(p) {
  const self = requireBot();
  markActivity();

  const names = new Set(
    limitList(p.names, LIMITS.names).filter(Boolean),
  );
  const result = { stacks: 0, total: 0 };
  if (names.size === 0) return result;

  let items = [];
  try {
    items = self.inventory.items().filter(i => i && names.has(i.name));
  } catch (e) {
    return result;
  }

  for (const item of items) {
    if (bot !== self) break;  // бот переподключился/умер — прекращаем
    try {
      const count = item.count;
      await self.tossStack(item);
      result.stacks++;
      result.total += count;
      await new Promise(r => setTimeout(r, 50));
    } catch (e) {}
  }

  try { sendEvent('inventory_status', buildSlowStatus()); } catch (e) {}
  return result;
}

async function cmd_attack_nearest(p) {
  const self = bot;
  if (!self || !self.entity) {
    return { attacked: false, reason: 'not_connected' };
  }
  markActivity();

  const names = new Set(
    limitList(p.names, LIMITS.names).filter(Boolean),
  );
  if (names.size === 0) {
    return { attacked: false, reason: 'no_names' };
  }

  const maxDist = clampNumber(p.max_dist, 3.0, 0.1, LIMITS.maxDist);
  const pos = self.entity.position;
  let best = null;
  let bestD2 = maxDist * maxDist;

  for (const id in self.entities) {
    const e = self.entities[id];
    if (!e || !e.position || !e.name) continue;
    if (!names.has(e.name)) continue;
    const d2 = pos.distanceSquared(e.position);
    if (d2 < bestD2) { bestD2 = d2; best = e; }
  }

  if (!best) return { attacked: false, reason: 'no_target' };

  try { await self.lookAt(best.position.offset(0, 1.6, 0), true); } catch (e) {}
  try {
    self.attack(best);
    return {
      attacked: true,
      target: best.name,
      distance: Math.sqrt(bestD2),
    };
  } catch (e) {
    return { attacked: false, reason: 'attack_failed', error: String(e) };
  }
}

async function cmd_follow_player(p) {
  const self = requireBot();
  markActivity();

  const username = typeof p.username === 'string' ? p.username : '';
  if (!username) throw new Error('username required');
  const player = (self.players || {})[username];
  if (!player) throw new Error(`player ${username} not found`);
  if (!player.entity) throw new Error(`player ${username} entity is null`);

  const distance = clampInt(p.distance, 2, 1, LIMITS.followDistance);
  self.pathfinder.setGoal(new GoalFollow(player.entity, distance), true);
  return { ok: true };
}

async function cmd_stop_pathfind() {
  if (!bot) return { ok: false, reason: 'not_connected' };
  try {
    bot.pathfinder.stop();
  } catch (e) {
    try { bot.pathfinder.setGoal(null); } catch (e2) {}
  }
  return { ok: true };
}

async function cmd_inventory() {
  if (!bot) return { connected: false, inventory: {}, empty_slots: 0 };
  return { connected: true, ...buildSlowStatus() };
}

async function cmd_entities() {
  if (!bot || !bot.entity) return [];
  const pos = bot.entity.position;
  const out = [];

  for (const id in bot.entities) {
    const e = bot.entities[id];
    if (!e) continue;
    let distance = null;
    try {
      if (e.position) distance = pos.distanceTo(e.position);
    } catch (err) {}
    out.push({
      id,
      type: e.type || '',
      name: e.name || '',
      username: e.username || '',
      kind: e.kind || '',
      position: toPlainPos(e.position),
      distance,
      health: safeNumber(e.health),
    });
  }

  out.sort((a, b) => {
    const da = a.distance == null ? Infinity : a.distance;
    const db = b.distance == null ? Infinity : b.distance;
    return da - db;
  });
  return out;
}

const COMMANDS = {
  connect: cmd_connect,
  disconnect: cmd_disconnect,
  chat: cmd_chat,
  status: cmd_status,
  game_info: cmd_game_info,
  get_player_distance: cmd_get_player_distance,
  respawn: cmd_respawn,
  jump: cmd_jump,
  equip: cmd_equip,
  consume: cmd_consume,
  find_blocks: cmd_find_blocks,
  blocks_at: cmd_blocks_at,
  collect_blocks: cmd_collect_blocks,
  stop_collect: cmd_stop_collect,
  toss_items: cmd_toss_items,
  attack_nearest: cmd_attack_nearest,
  follow_player: cmd_follow_player,
  stop_pathfind: cmd_stop_pathfind,
  inventory: cmd_inventory,
  entities: cmd_entities,
};

// ---------- АДАПТИВНЫЙ СТАТУС ----------
// Счётчик: 1 = отправляем статус, 0 = пропускаем.
// В простое — 1 Гц, при активности — 2 Гц.
let _statusCounter = 0;

setInterval(() => {
  if (!bot) return;
  const idle = (Date.now() - _lastActivity) > 3000;
  _statusCounter++;
  if (idle) {
    if (_statusCounter % 2 !== 0) return;  // 1 Гц в простое
  }
  try { sendEvent('status', buildFastStatus()); } catch (e) {}
}, 500);

setInterval(() => {
  if (!bot) return;
  try { sendEvent('inventory_status', buildSlowStatus()); } catch (e) {}
}, STATUS_SLOW_MS);

const readline = require('readline');
const rl = readline.createInterface({ input: process.stdin, terminal: false });

rl.on('line', async (line) => {
  line = line.trim();
  if (!line) return;
  if (line.length > LIMITS.line) {
    log('error', 'line too long');
    return;
  }
  let msg;
  try { msg = JSON.parse(line); }
  catch (e) { log('error', `bad JSON: ${line.slice(0, 80)}`); return; }

  if (!msg || typeof msg !== 'object' || Array.isArray(msg)) {
    log('error', 'bad message: not an object');
    return;
  }

  const id = msg.id;
  const cmd = msg.cmd;
  const params = (msg.params && typeof msg.params === 'object'
    && !Array.isArray(msg.params)) ? msg.params : {};
  const handler = COMMANDS[cmd];
  if (!handler) { sendResponse(id, null, `unknown command: ${cmd}`); return; }

  try {
    const result = await handler(params);
    sendResponse(id, result, null);
  } catch (e) {
    sendResponse(id, null, e.message || String(e));
  }
});

// Не роняем мост из-за rejected promise внутри mineflayer/плагинов:
// Python получит bridge_closed только если процесс действительно упал.
process.on('unhandledRejection', (e) => {
  try {
    log('error', `unhandledRejection: ${e && e.message ? e.message : e}`);
  } catch (err) {}
});

rl.on('close', () => {
  if (bot) { try { bot.quit(); } catch (e) {} }
  process.exit(0);
});

log('info', 'bot_server started');
