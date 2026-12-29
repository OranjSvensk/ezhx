// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0

// The crew: a small pixel character for each agent that shows what it is really doing, and the weather around them.
const Crew = (() => {
// rows: where each row of the body starts and how wide it is, on a grid of 32 by 32, with the last row at 26.
// tones: outline, deep shade, shade, body, warm, light and sparkle. marks: small spots of another tone, as column, row and tone.
// eyes: the left eye's column and its row in the body. hat: its column, width and row. legs: their columns and first row.
const SCARF = ['#d8393f', '#ff7a78', '#b92d33'];
const CREW = {
  claude: { name: 'Milo', fruit: 'A peach', tones: ['#6e2c1e', '#b85a40', '#d27454', '#e8916f', '#f4aa8b', '#ffcbb0', '#fff1e6'], cheek: '#e0566a', scarf: SCARF, eyes: [12, 6], hat: [8, 16, 2], legs: [11, 18, 27],
    marks: [[16, 0, 0], [15, 1, 1], [16, 1, 0], [15, 2, 1], [16, 2, 1], [15, 3, 2], [14, 4, 2], [16, 13, 1], [16, 14, 0]], blush: [[19, 3, 3], [20, 4, 4], [21, 5, 3], [22, 6, 2], [8, 10, 3], [9, 11, 3]], rows: [[9, 14], [8, 16], [7, 18], [6, 20], [6, 20], [6, 20], [6, 20], [6, 20], [6, 20], [7, 18], [7, 18], [8, 16], [9, 14], [11, 10], [14, 4]] },
  codex: { name: 'Finn', fruit: 'A lime', tones: ['#2d4a14', '#4f8426', '#6fa836', '#93cf52', '#aee06c', '#cff193', '#f6ffe2'], cheek: '#ff9a8a', scarf: SCARF, eyes: [12, 6], hat: [8, 16, 2], legs: [11, 18, 27],
    marks: [[20, 3, 2], [9, 9, 2], [22, 9, 1], [13, 12, 1], [19, 11, 2], [10, 11, 2]], rows: [[14, 4], [12, 8], [10, 12], [8, 16], [7, 18], [6, 20], [6, 20], [6, 20], [6, 20], [7, 18], [7, 18], [8, 16], [10, 12], [12, 8], [14, 4]] },
  agy: { name: 'Remy', fruit: 'A banana', tones: ['#6e4c0c', '#b98516', '#dca722', '#ffd84a', '#ffe577', '#fff3b0', '#fffce8'], cheek: '#ff9a7a', scarf: SCARF, eyes: [11, 6], hat: [13, 10, 1], legs: [14, 19, 26],
    marks: [[18, 3, 2], [19, 9, 1], [12, 13, 2], [18, 13, 1]], rows: [[16, 5], [14, 8], [13, 9], [12, 10], [11, 11], [10, 12], [10, 12], [9, 12], [9, 12], [9, 12], [9, 12], [9, 12], [10, 12], [10, 12], [11, 12], [12, 12], [14, 11], [17, 8]] },
  local: { name: 'Casey', fruit: 'An orange', tones: ['#5a2408', '#b8500f', '#dd6a16', '#f58a1f', '#ffa53d', '#ffc56b', '#fff0cf'], cheek: '#ff7a5c', scarf: ['#3f78d8', '#86aef5', '#2c58a8'], eyes: [12, 6], hat: [8, 16, 2], legs: [11, 18, 27],
    marks: [[19, 3, 2], [21, 5, 2], [9, 8, 2], [22, 9, 1], [13, 12, 1], [18, 13, 1], [20, 11, 1], [10, 11, 2]], rows: [[11, 10], [9, 14], [8, 16], [7, 18], [6, 20], [6, 20], [6, 20], [6, 20], [6, 20], [6, 20], [6, 20], [7, 18], [8, 16], [9, 14], [11, 10]] },
};
// A leaf, and a stem that stays still while the leaf moves. The letters are its outline, green, shade and light.
const GREEN = { i: '#1f4a14', g: '#5fae3a', d: '#3f8427', l: '#9ad863', s: '#6b4423', k: '#4a2d14' };
const LEAF = ['....iiii.', '.iiglggdi', 'iglllgdi.', '.igggdi..', '..iiii...'], SMALL_LEAF = ['.iii..', 'igllii', '.idggi', '..iii.'], STEM = ['s.', 'ss', 'sk'];

// Shade a body once: the light comes from the top left, as on the app's own icon.
const shaded = {};
function shade(who) {
  if (shaded[who]) return shaded[who];
  const { rows, tones, marks, blush = [] } = CREW[who], tall = rows.length, out = [], has = (x, n) => rows[n] && x >= rows[n][0] && x < rows[n][0] + rows[n][1];
  rows.forEach(([start, wide], n) => {
    let last = null;
    for (let x = start; x < start + wide; x++) {
      const across = (x + 0.5 - start - wide / 2) / (wide / 2), along = (n + 0.5 - tall / 2) / (tall / 2), light = -across * 0.62 - along * 0.78;
      const edge = !has(x - 1, n) || !has(x + 1, n) || !has(x, n - 1) || !has(x, n + 1), mark = marks.find(([a, b]) => a === x && b === n);
      const tone = edge && !mark ? tones[0] : mark ? tones[mark[2]] : blush.some(([a, b, w]) => b === n && x >= a && x < a + w) ? '#f08579' : tones[light < -0.72 ? 1 : light < -0.4 ? 2 : light < 0.26 ? 3 : light < 0.62 ? 4 : 5];
      if (last && last[3] === tone) last[2]++; else out.push(last = [n, x, 1, tone]);
    }
  });
  const [left] = rows[3];
  for (const [x, n, w] of [[left + 3, 2, 2], [left + 2, 3, 2], [left + 2, 4, 1]]) if (has(x, n)) out.push([n, x, w, tones[6]]);
  return shaded[who] = out;
}

const INK = '#1b1512', GREY = '#9a9a94', RED = '#7a2222';
const SEASONS = ['winter', 'spring', 'summer', 'autumn'], ACCENTS = ['orange', 'lime', 'blueberry', 'strawberry'];
const TIMES = ['morning', 'golden', 'night', 'off'];
const HOLIDAYS = ['none', 'christmas', 'newyear', 'halloween', 'valentine'];
const ACCESSORIES = ['auto', 'none', 'scarf', 'flower', 'shades', 'hat', 'santa', 'witch', 'beanie', 'crown', 'bow', 'headphones', 'wizard'];
const SEASON_WEAR = { winter: 'scarf', spring: 'flower', summer: 'shades', autumn: 'hat' };
const ACCENT_BURST = {
  orange: ['#f58a1f', '#ffc56b', '#5fae3a', '#fff0cf'],
  lime: ['#93cf52', '#cff193', '#4f8426', '#f6ffe2'],
  blueberry: ['#7ea6ff', '#b5ceff', '#3b62b8', '#eef4ff'],
  strawberry: ['#ff8aa0', '#ffc4d0', '#d9467a', '#fff0f4'],
};
const PLAYFUL = {
  think: ['is thinking', 'is mulling it over', 'is connecting the dots'],
  read: ['is reading', 'is reading between the lines', 'is checking the files'],
  edit: ['is editing', 'is tidying the lines', 'is writing code'],
  cmd: ['is running something', 'is tapping away', 'is trying a command'],
  search: ['is searching', 'is poking around', 'is hunting for clues'],
  idle: ['is ready when you are', 'is hanging out', 'is keeping watch'],
  queue: ['has your next note tucked away', 'will read that right after'],
  mug: ['is taking a cozy sip', 'is warming up'],
  yoyo: ['is practicing a trick', 'is passing the time'],
  dizzy: ['is a little dizzy!', 'needs a second to spin back'],
  lounge: ['is chiming in', 'is sharing a thought'],
  tired: ['is running low on energy'],
};

// Your choices, kept in this window's own storage -------------------------------
const look = {
  crew: true, season: 'auto', weather: true, accessories: 'auto', perAgent: {},
  holidays: true, dayNight: 'auto', fidgets: true, uiEffects: true, sound: false,
  accent: 'orange', names: {},
};
try {
  const kept = JSON.parse(localStorage.getItem('look')) ?? {};
  if (typeof kept.crew === 'boolean') look.crew = kept.crew;
  if (['off', ...SEASONS].includes(kept.season)) look.season = kept.season;
  if (typeof kept.weather === 'boolean') look.weather = kept.weather;
  if (['auto', 'off', 'custom'].includes(kept.accessories)) look.accessories = kept.accessories;
  for (const who of Object.keys(CREW)) {
    if (ACCESSORIES.includes(kept.perAgent?.[who])) look.perAgent[who] = kept.perAgent[who];
    if (typeof kept.names?.[who] === 'string') look.names[who] = kept.names[who].slice(0, 16);
  }
  if (typeof kept.holidays === 'boolean') look.holidays = kept.holidays;
  if (['auto', ...TIMES].includes(kept.dayNight)) look.dayNight = kept.dayNight;
  if (typeof kept.fidgets === 'boolean') look.fidgets = kept.fidgets;
  if (typeof kept.uiEffects === 'boolean') look.uiEffects = kept.uiEffects;
  if (typeof kept.sound === 'boolean') look.sound = kept.sound;
  if (ACCENTS.includes(kept.accent)) look.accent = kept.accent;
} catch { /* the usual look */ }

const name = who => look.names[who] || CREW[who].name;
const seasonOf = (choice, month) => choice === 'auto' ? SEASONS[Math.floor(((month + 1) % 12) / 3)] : choice;
const season = () => seasonOf(look.season, new Date().getMonth());
const timeOfDayOf = (choice, hour) => choice === 'auto' ? (hour >= 5 && hour < 10 ? 'morning' : hour >= 16 && hour < 20 ? 'golden' : (hour >= 21 || hour < 5) ? 'night' : 'off') : choice;
const timeOfDay = () => timeOfDayOf(look.dayNight, new Date().getHours());
function holidayOf(date = new Date()) {
  const m = date.getMonth() + 1, d = date.getDate();
  if ((m === 12 && d >= 31) || (m === 1 && d <= 2)) return 'newyear';
  if (m === 12 && d >= 20 && d <= 26) return 'christmas';
  if (m === 10 && d >= 25 && d <= 31) return 'halloween';
  if (m === 2 && d >= 10 && d <= 16) return 'valentine';
  return 'none';
}
const holiday = () => look.holidays ? holidayOf() : 'none';
function accessoryOf(who, wear = season(), date = new Date()) {
  if (look.accessories === 'off') return 'none';
  const picked = look.accessories === 'custom' ? look.perAgent[who] : 'auto';
  if (picked && picked !== 'auto') return picked;
  if (look.holidays) {
    const m = date.getMonth() + 1, d = date.getDate();
    if (m === 12 && (d === 24 || d === 25)) return 'santa';
    if (m === 10 && d >= 25 && d <= 31) return 'witch';
  }
  return SEASON_WEAR[wear] ?? 'none';
}
function sayOf(pose, fallback, seed = 0) {
  const list = look.uiEffects && PLAYFUL[pose];
  return list ? list[Math.abs(seed) % list.length] : fallback;
}

// Optional gentle 8-bit sounds (off by default, Web Audio only) -----------------
let audio;
const CHIMES = {
  done: [[523, .08], [659, .08], [784, .14]],
  ask: [[587, .07], [440, .1]],
  poke: [[660, .05]],
  keep: [[523, .07], [659, .07], [784, .07], [1046, .16]],
};
function chime(kind) {
  if (!look.sound || calm() || typeof AudioContext === 'undefined') return;
  try {
    audio ??= new AudioContext();
    if (audio.state === 'suspended') audio.resume().catch(() => {});
    let at = audio.currentTime;
    for (const [freq, dur] of CHIMES[kind] ?? []) {
      const osc = audio.createOscillator(), gain = audio.createGain();
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(freq, at);
      gain.gain.setValueAtTime(0.04, at);
      gain.gain.exponentialRampToValueAtTime(0.0008, at + dur);
      osc.connect(gain);
      gain.connect(audio.destination);
      osc.start(at);
      osc.stop(at + dur);
      at += dur * 0.9;
    }
  } catch { /* audio blocked or unsupported */ }
}

// What an agent is doing right now, from its own events. shape says what kind of step a tool is.
const POSES = { read: 'read', find: 'search', edit: 'edit', no: 'edit', cmd: 'cmd', plus: 'cmd' };
function doing(events, shape) {
  let open = [];
  for (const { kind, data } of events) {
    if (kind === 'tool_started') open.push(data);
    if (kind === 'tool_finished') open = open.filter(each => each.id !== data.id);
    if (kind === 'approval_answered' && !data.allow) open.pop();
  }
  if (open.length) return POSES[shape(open.at(-1).tool)] ?? 'think';
  const last = events.at(-1);
  return last?.kind === 'tool_finished' && !last.data.worked ? 'oops' : 'think';
}

// Drawing one character -----------------------------------------------------------
let beat = 0, poked = -99, pokeStreak = 0, idleBeats = 0, workStarted = 0, mouse = null;
const walk = { at: 0, to: 0 };
const calm = () => matchMedia('(prefers-reduced-motion:reduce)').matches;
function sketch(pen, who, pose, { t = 0, small = false, poke = -1, step = false, gaze = null, wear = 'off', badge = null, still = false } = {}) {
  const { rows, tones, cheek, scarf, eyes, hat, legs } = CREW[who], [line, dark] = tones, air = who === 'agy';
  const put = (x, y, w, h, colour) => { pen.fillStyle = colour; pen.fillRect(x, y, w, h); };
  const lay = (picture, x, y) => picture.forEach((row, n) => [...row].forEach((sign, on) => { if (GREEN[sign]) put(x + on, y + n, 1, 1, GREEN[sign]); }));
  const from = (x, y) => pen.setTransform(1, 0, 0, 1, x - (small ? 4 : 0), y - (small ? 7 : 0));
  const hops = pose === 'done' || poke >= 0, hop = hops && !still ? [0, -2, -4, -5, -4, -2, 0, 0][(poke >= 0 ? poke : t) % 8] : 0;
  const lift = !air ? hop : small ? -((t >> 3) & 1) : hops ? hop - 2 : [-2, -2, -3, -3, -4, -4, -3, -3][(t >> 1) % 8];
  const shake = (pose === 'oops' || pose === 'dizzy') && !still && (pose === 'dizzy' || t % 24 < 6) ? t % 2 ? 1 : -1 : 0;
  const breath = !lift && !air ? (t >> (pose === 'sleep' ? 3 : 2)) & 1 : 0;
  from(0, 0);
  put(11 - Math.round(lift / 2), 30, 10 + 2 * Math.round(lift / 2), 1, '#0005');
  from(shake, lift);
  const foot = air ? 29 : 30;
  for (const [n, on] of [[0, step && t % 2], [1, step && !(t % 2)]]) { put(legs[n], legs[2], 3, foot - legs[2] - on, dark); put(legs[n], foot - 1 - on, 3, 1, line); }
  const top = 27 - rows.length + breath, sway = (t >> 3) & 1, sag = pose === 'oops' || pose === 'sad' || pose === 'tired' ? 2 : 0;
  for (const [n, at, wide, tone] of shade(who)) put(at, top + n, wide, 1, tone);
  if (who === 'claude') { lay(SMALL_LEAF.map(row => [...row].reverse().join('')), 9 - sway, top - 3 + sag); lay(LEAF, 17 + sway, top - 5 + sag); lay(STEM, 15, top - 2); }
  if (who === 'codex') { lay(LEAF, 17 + sway, top - 4 + sag); lay(STEM, 15, top - 2); }
  if (who === 'local') { lay(LEAF, 16 + sway, top - 5 + sag); lay(STEM, 14, top - 3); }
  if (who === 'agy') {
    put(17, top - 3, 4, 4, line); put(18, top - 2, 2, 3, tones[2]); put(17, top - 4, 4, 1, '#4a2d14');
    put(23, top + 16, 2, 2, '#4a2d14');
    for (let n = 6; n < 15; n++) put(rows[n][0] + 8, top + n, 1, 1, tones[2]);
  }
  // the face
  const x = eyes[0], y = top + eyes[1];
  let [dx, dy] = gaze ?? (pose === 'idle' ? [[0, 0, 1, 1, 0, 0, -1, -1][(t >> 3) % 8], 0] : [0, 0]);
  if (pose === 'think') [dx, dy] = [1, -1];
  if (pose === 'read' || pose === 'cmd' || pose === 'queue') [dx, dy] = [0, 1];
  if (pose === 'edit') [dx, dy] = [1, 1];
  if (pose === 'yoyo') [dx, dy] = [-1, 1];
  for (const eye of [x, x + 6]) {
    if (pose === 'sleep' || (pose === 'tired' && t % 12 < 3)) put(eye - 1, y + 2, 3, 1, INK);
    else if (pose === 'dizzy') { put(eye, y, 1, 1, INK); put(eye + 2, y, 1, 1, INK); put(eye + 1, y + 1, 1, 1, INK); put(eye, y + 2, 1, 1, INK); put(eye + 2, y + 2, 1, 1, INK); }
    else if (t % 30 === 29) put(eye, y + 2, 2, 1, INK);
    else { put(eye + dx, y + dy, 2, 3, INK); put(eye + dx, y + dy, 1, 1, '#fff'); }
  }
  put(x - 2, y + 3, 2, 1, cheek); put(x + 8, y + 3, 2, 1, cheek);
  if (hops || pose === 'ask' || pose === 'lounge') { put(x + 2, y + 4, 4, 1, RED); put(x + 3, y + 5, 2, 1, RED); }
  else if (pose === 'dizzy') { put(x + 2, y + 4, 1, 1, INK); put(x + 3, y + 5, 2, 1, INK); put(x + 5, y + 4, 1, 1, INK); }
  else { put(x + 3, y + 4, 2, 1, INK); if (sag) { put(x + 2, y + 5, 1, 1, INK); put(x + 5, y + 5, 1, 1, INK); } }
  // accessory (resolved from season/holiday or per-agent custom pick)
  const item = ACCESSORIES.includes(wear) ? wear : SEASON_WEAR[wear] ?? 'none';
  if (item === 'scarf') {
    const at = eyes[1] + 6, [left, wide] = rows[at];
    for (const n of [0, 1]) { put(rows[at + n][0], top + at + n, rows[at + n][1], 1, scarf[0]); for (let on = 1; on < rows[at + n][1]; on += 3) put(rows[at + n][0] + on, top + at + n, 1, 1, scarf[1]); }
    put(left + wide - 5, top + at + 2, 3, 3 - sway, scarf[2]);
  }
  if (item === 'flower') { const left = rows[2][0] + 1; put(left, top + 1, 3, 3, '#ffb7d2'); put(left - 1, top + 2, 5, 1, '#ffb7d2'); put(left + 1, top, 1, 5, '#ffb7d2'); put(left + 1, top + 2, 1, 1, '#d9467a'); }
  if (item === 'shades') { put(x - 1, y, 10, 1, INK); for (const on of [x - 1, x + 5]) { put(on, y, 4, 3, INK); put(on + 1, y + 1, 1, 1, '#fff'); } }
  if (item === 'hat') { const [left, wide, on] = hat; put(left, top + on, wide, 1, '#6d4025'); put(left + 3 - (wide < 12), top + on - 4, wide - 6 + 2 * (wide < 12), 4, '#9b6238'); put(left + 3 - (wide < 12), top + on - 1, wide - 6 + 2 * (wide < 12), 1, '#e0702a'); }
  if (item === 'santa') {
    const [left, wide, on] = hat, mid = left + Math.floor(wide / 2);
    put(left + 1, top + on - 1, wide - 2, 2, '#fff');
    put(left + 2, top + on - 4, wide - 4, 3, '#d8393f');
    put(left + 4, top + on - 6, Math.max(4, wide - 8), 2, '#d8393f');
    put(mid + 3, top + on - 5 + sway, 2, 2, '#fff');
  }
  if (item === 'witch') {
    const [left, wide, on] = hat, mid = left + Math.floor(wide / 2);
    put(left, top + on, wide, 1, '#2b1b42');
    put(mid - 4, top + on - 3, 8, 3, '#462a6e');
    put(mid - 3, top + on - 1, 6, 1, '#f5a623');
    put(mid - 2, top + on - 6, 5, 3, '#462a6e');
    put(mid - 1 + sway, top + on - 8, 2, 2, '#462a6e');
  }
  if (item === 'beanie') {
    const [left, wide, on] = hat, mid = left + Math.floor(wide / 2);
    put(left + 1, top + on - 1, wide - 2, 2, scarf[0]);
    for (let k = left + 2; k < left + wide - 2; k += 2) put(k, top + on - 1, 1, 2, scarf[2]);
    put(left + 2, top + on - 4, wide - 4, 3, scarf[0]);
    put(mid - 1, top + on - 6, 2, 2, scarf[1]);
  }
  if (item === 'crown') {
    const mid = x + 4;
    put(mid - 4, top, 8, 2, '#f2bd3c');
    put(mid - 4, top - 2, 2, 2, '#ffe9a0');
    put(mid - 1, top - 3, 2, 3, '#ffe9a0');
    put(mid + 2, top - 2, 2, 2, '#ffe9a0');
    put(mid - 1, top, 2, 1, '#ff6f91');
  }
  if (item === 'bow') {
    const bx = rows[2][0] + rows[2][1] - 5, by = top;
    put(bx, by, 2, 3, '#ff6f91'); put(bx + 3, by, 2, 3, '#ff6f91'); put(bx + 2, by + 1, 1, 1, '#d9467a');
  }
  if (item === 'headphones') {
    const [left, wide] = rows[eyes[1]];
    put(left - 1, y - 1, 2, 4, '#363b47'); put(left + wide - 1, y - 1, 2, 4, '#363b47');
    put(left, y, 1, 2, '#7ea6ff'); put(left + wide - 1, y, 1, 2, '#7ea6ff');
    put(left + 1, top - 1, wide - 2, 1, '#363b47');
    put(left, top, 1, y - top - 1, '#363b47'); put(left + wide - 1, top, 1, y - top - 1, '#363b47');
  }
  if (item === 'wizard') {
    const [left, wide, on] = hat, mid = left + Math.floor(wide / 2);
    put(left, top + on, wide, 1, '#1e3570');
    put(mid - 4, top + on - 3, 8, 3, '#2d4ea8');
    put(mid - 2, top + on - 6, 5, 3, '#2d4ea8');
    put(mid - 1 + sway, top + on - 8, 2, 2, '#2d4ea8');
    put(mid - 2, top + on - 2, 1, 1, '#ffd84a'); put(mid + 1, top + on - 4, 1, 1, '#ffd84a');
  }
  // the arms
  const arm = top + 7, left = rows[7][0] - 2, right = rows[7][0] + rows[7][1], tap = pose === 'cmd' && t % 2;
  if (pose === 'done') { for (const on of [left, right]) put(on, top + 1, 2, 4, dark); put(left + 1, top + 4, 3, 2, dark); put(right - 2, top + 4, 3, 2, dark); }
  else {
    put(left, arm - (tap ? 1 : 0), 2, 4, dark); put(left, arm + 3 - (tap ? 1 : 0), 2, 1, line);
    if (pose === 'ask') { put(right - 2, top + 5, 3, 2, dark); put(right + ((t >> 1) & 1), top + 2, 2, 5, dark); } else { const up = pose === 'cmd' && !tap ? 1 : 0; put(right, arm - up, 2, 4, dark); put(right, arm + 3 - up, 2, 1, line); }
  }
  // what it holds
  if (pose === 'read') {
    put(8, 24, 16, 6, '#8a5a34'); put(9, 23, 7, 6, '#fff'); put(16, 23, 7, 6, '#efe2cd');
    for (const line of [24, 26]) { put(10, line, 5, 1, '#b7b0a5'); put(17, line, 5, 1, '#b7a98f'); }
    const page = t % 14;
    if (page > 9 && page < 13) put([17, 15, 11][page - 10], [22, 21, 22][page - 10], [4, 2, 4][page - 10], 6, '#ffd9a8');
  }
  if (pose === 'edit') {
    const on = t % 8, tip = 25 - (t % 2);
    put(17, 24, 12, 6, '#b9b4aa'); put(18, 25, 10, 4, '#fff'); put(19, 26, Math.min(7, on + 1), 1, '#8b867d');
    if (t % 16 > 7) put(19, 28, 5, 1, '#8b867d');
    put(19 + on, tip, 1, 1, INK); for (let n = 1; n < 5; n++) put(19 + on + n, tip - n, 2, 1, '#ff9d2e'); put(24 + on, tip - 5, 2, 1, '#ff8a9a');
  }
  if (pose === 'cmd') {
    put(8, 23, 16, 6, '#6a7180'); put(9, 24, 14, 5, '#20242a'); put(6, 29, 20, 1, '#9aa1af');
    for (const [a, b] of [[10, 25], [11, 26], [10, 27]]) put(a, b, 1, 1, '#8ff0a4');
    put(13, 26, t % 9, 1, '#8ff0a4'); if (t & 2) put(13 + t % 9, 26, 1, 1, '#fff');
  }
  if (pose === 'queue') {
    put(18, 23, 9, 6, '#fff8ea'); put(18, 23, 9, 1, '#d2b48c'); put(19, 24, 1, 1, '#d2b48c'); put(25, 24, 1, 1, '#d2b48c'); put(20, 25, 5, 1, '#d2b48c'); put(22, 26, 1, 1, '#e85d75');
  }
  if (pose === 'mug') {
    put(20, 23, 5, 5, '#fff4e6'); put(20, 23, 5, 1, '#7a4b2a'); put(25, 24, 1, 3, '#fff4e6');
    const steam = (t >> 2) % 3;
    put(21, 21 - steam, 1, 1, '#fff9'); put(23, 20 - ((steam + 1) % 3), 1, 1, '#fff9');
  }
  if (pose === 'yoyo') {
    const drop = [0, 1, 2, 3, 4, 3, 2, 1][t % 8];
    put(5, arm + 3, 1, 3 + drop, '#ddd');
    put(4, arm + 6 + drop, 3, 3, '#e85d75'); put(5, arm + 7 + drop, 1, 1, '#ffd84a');
  }
  if (pose === 'search') {
    const a = x + 4 + [-4, -2, 0, 2, 4, 2, 0, -2][(t >> 1) % 8], b = y + 1, rim = '#59606c';
    put(a - 3, b - 3, 6, 6, '#d9ecff70'); put(a - 2, b - 4, 4, 1, rim); put(a - 2, b + 3, 4, 1, rim); put(a - 4, b - 2, 1, 4, rim); put(a + 3, b - 2, 1, 4, rim);
    for (const [c, d] of [[-3, -3], [2, -3], [-3, 2], [2, 2]]) put(a + c, b + d, 1, 1, rim);
    put(a + 3, b + 3, 2, 2, '#8a5a34'); put(a + 5, b + 5, 2, 2, '#8a5a34');
  }
  if (pose === 'oops' || pose === 'tired') { const drop = top - 1 + (t >> 1) % 5; put(right - 1, drop, 2, 2, '#7cc4ff'); put(right - 1, drop - 1, 1, 1, '#7cc4ff'); }
  // signs that float above
  from(0, 0);
  const bob = (t >> 2) & 1;
  if (poke >= 0 && pose !== 'dizzy') { const up = 6 - (poke >> 1); for (const [a, b, w] of [[24, 0, 2], [27, 0, 2], [24, 1, 5], [25, 2, 3], [26, 3, 1]]) put(a, up + b, w, 1, '#ff6f91'); }
  else if (pose === 'dizzy') { const s = t % 6; put(7 + s, 2 + bob, 2, 2, '#ffd84a'); put(23 - s, 4 - bob, 2, 2, '#ff8aa0'); }
  else if (pose === 'lounge' && !small) { put(22, 2 + bob, 8, 6, '#fff'); put(23, 8 + bob, 2, 1, '#fff'); for (let n = 0; n < 3; n++) put(23 + n * 2, 4 + bob, 1, 1, GREY); }
  else if (pose === 'think') for (let n = 0; n < 3; n++) put(22 + n * 3, 8 - ((t >> 1) % 5 === n ? 2 : 0), 2, 2, GREY);
  else if (pose === 'ask' && !small) { put(22, 1 + bob, 9, 7, '#f58220'); put(23, bob, 7, 9, '#f58220'); put(23, 9 + bob, 2, 1, '#f58220'); for (const [a, b, w] of [[25, 2, 3], [27, 3, 1], [26, 4, 1], [26, 6, 1]]) put(a, b + bob, w, 1, INK); }
  else if (pose === 'done') {
    const on = t % 8, out = on >> 1;
    for (const [a, b, c, d, colour] of [[7, 7, -1, -1, '#ffc53d'], [24, 7, 1, -1, '#ff7a9a'], [4, 15, -1, 0, '#7cc4ff'], [27, 15, 1, 0, '#ffc53d'], [12, 4, 0, -1, '#8ff0a4'], [22, 4, 0, -1, '#7cc4ff']]) {
      put(a + c * out, b + d * out, 1, 1, colour);
      if (on < 5) { put(a + c * out - 1, b + d * out, 3, 1, colour); put(a + c * out, b + d * out - 1, 1, 3, colour); }
    }
  } else if (pose === 'sleep') { const up = (t >> 2) % 6; if (up < 5) { put(23, 11 - up, 4, 1, GREY); put(25, 12 - up, 1, 1, GREY); put(24, 13 - up, 1, 1, GREY); put(23, 14 - up, 4, 1, GREY); } if (up > 2) put(28, 8 - up, 2, 2, GREY); }
  // optional subtle box / on-this-PC cue
  if (!small && badge === 'box') { put(2, 24, 4, 4, '#2f6f62'); put(3, 25, 2, 2, '#9be0ae'); }
  if (!small && badge === 'here') { put(2 + ((t >> 2) & 1), 25, 3, 1, '#f58220'); put(1, 27, 3, 1, '#ffc56b'); }
}

// The page asks for a character as HTML; tick() then draws it. small leaves out the space around it.
const canvas = (who, pose, size, small = true, badge = '') => `<canvas class="crew" width="${small ? 24 : 32}" height="${small ? 24 : 32}" data-who="${who}" data-pose="${pose}" data-size="${size}"${badge ? ` data-badge="${badge}"` : ''} aria-hidden="true"></canvas>`;
let lastHeroPose = '';
function show() {
  const still = calm(), baseWear = season(), tod = timeOfDay(), hero = document.getElementById('hero');
  hero?.parentNode.style.setProperty('--x', `${still ? 0 : walk.at}px`);
  for (const each of document.querySelectorAll('canvas.crew')) {
    const { who, badge } = each.dataset, pen = each.getContext('2d'), small = each.width < 32, mine = hero?.contains(each);
    let pose = each.dataset.pose;
    if (mine && !still && pose !== lastHeroPose) { lastHeroPose = pose; if (pose === 'idle') idleBeats = 0; if (['think', 'read', 'edit', 'cmd', 'search'].includes(pose) && !workStarted) workStarted = Date.now(); if (!['think', 'read', 'edit', 'cmd', 'search', 'ask'].includes(pose)) workStarted = 0; }
    if (mine && !still && beat - poked < 10 && pokeStreak >= 3) pose = 'dizzy';
    else if (mine && !still && look.fidgets && pose === 'idle' && idleBeats > 45) pose = (Math.floor(idleBeats / 50) % 2 ? 'yoyo' : 'mug');
    else if (mine && !still && look.fidgets && pose === 'idle' && tod === 'night' && beat % 80 < 30) pose = 'mug';
    let gaze = null;
    if (mouse && !still && !small) { const box = each.getBoundingClientRect(), a = mouse[0] - box.x - box.width / 2, b = mouse[1] - box.y - box.height / 2; gaze = [a > 30 ? 1 : a < -30 ? -1 : 0, b > 40 ? 1 : b < -40 ? -1 : 0]; }
    pen.setTransform(1, 0, 0, 1, 0, 0);
    pen.clearRect(0, 0, 32, 32);
    sketch(pen, who, pose, { t: still ? 0 : beat + Object.keys(CREW).indexOf(who) * 5, small, still, gaze, wear: accessoryOf(who, baseWear), badge, poke: mine && !still && beat - poked < 8 ? beat - poked : -1, step: mine && !still && walk.at !== walk.to });
  }
}

// The weather, behind the words and only where nothing has to be reviewed -----------------
const DOT = 3, STEP = 4, snap = value => Math.round(value / DOT) * DOT;
const FALLS = { spring: ['#ffb7d2', '#ffd3e3', '#ff9cc0'], summer: ['#ffd75e', '#ffe99a'], autumn: ['#e0702a', '#c9452b', '#e8a93a', '#9a5a2c'] }, PARTY = ['#ffc53d', '#ff7a9a', '#7cc4ff', '#8ff0a4'];
const bits = [], stars = [], heaps = new Map();
let sky, pen, flake = '#eef5ff', wide = 0, high = 0, ledges = [], swipe = 0, gust = 0, turn = 0, rainTimer = 0, blank = true, shoot = null;
const drop = (y = -8, special = false) => ({ x: Math.random() * wide, y, big: special || Math.random() < .3, special, v: .9 + Math.random() * 1.2, p: Math.random() * 6.3, s: 0, c: Math.floor(Math.random() * 12) });
const burst = (x, y, many, extra = {}) => { if (!calm() && sky) for (let n = 0; n < many; n++) bits.push({ ...drop(y), x, vx: (Math.random() - .5) * 8, vy: -3 - Math.random() * 5, ...extra }); };
function burstLedge(key) {
  const spot = ledges.find(each => each.key === key);
  if (!spot) return;
  for (let n = 0; n < 10; n++) burst(spot.x + Math.random() * spot.w, spot.y - 2, 1, { vx: (Math.random() - .5) * 6, vy: -2 - Math.random() * 4, party: look.uiEffects });
}
function seedStars() {
  stars.length = 0;
  for (let n = 0; n < Math.min(45, Math.floor(wide / 28)); n++) stars.push({ x: snap(Math.random() * wide), y: snap(Math.random() * high * 0.6), p: Math.random() * 6.3 });
}
function measure() {
  if (!sky) return;
  if (wide !== innerWidth || high !== innerHeight) {
    const sharp = Math.min(2, devicePixelRatio || 1);
    [wide, high] = [innerWidth, innerHeight];
    [sky.width, sky.height] = [wide * sharp, high * sharp];
    pen.setTransform(sharp, 0, 0, sharp, 0, 0);
    seedStars();
  }
  const now = season(), spots = [...document.querySelectorAll('[data-ledge]')].map(each => { const box = each.getBoundingClientRect(); return [each.dataset.ledge, Math.round(box.x + 7), Math.round(box.y), box.width - 14]; });
  ledges = [...spots, ['floor', 0, high, wide]].filter(spot => spot[3] > 20).map(([key, x, y, w]) => {
    const size = Math.ceil(w / STEP);
    if (heaps.get(key)?.length !== size) heaps.set(key, Float32Array.from({ length: size }, (_, n) => now === 'winter' ? Math.min(1, n / 8, (size - 1 - n) / 8) * (4 + 2 * Math.sin(n / 9) + 1.5 * Math.sin(n / 3.7)) : 0));
    return { key, x, y, w, heap: heaps.get(key), most: key === 'floor' ? 12 : 9 };
  });
}
function restart() { bits.length = 0; heaps.clear(); measure(); if (look.weather && season() !== 'off') for (let n = 0; n < Math.min(60, wide / 20); n++) bits.push(drop(Math.random() * high)); }
function drawSprout(spot, stage) {
  const sx = snap(spot.x + 12), sy = snap(spot.y);
  pen.fillStyle = '#3f8427';
  pen.fillRect(sx, sy - DOT * (1 + stage), DOT, DOT * (1 + stage));
  if (stage >= 1) { pen.fillStyle = '#5fae3a'; pen.fillRect(sx - DOT, sy - DOT * 2, DOT, DOT); }
  if (stage >= 2) { pen.fillStyle = '#5fae3a'; pen.fillRect(sx + DOT, sy - DOT * 3, DOT, DOT); }
  if (stage >= 3) { pen.fillStyle = '#ff9cc0'; pen.fillRect(sx - DOT, sy - DOT * 4, DOT * 3, DOT); pen.fillStyle = '#ffd75e'; pen.fillRect(sx, sy - DOT * 4, DOT, DOT); }
}
function blow() {
  const now = season(), hol = holiday(), tod = timeOfDay(), on = look.weather && now !== 'off', hasSky = on || tod === 'night' || hol !== 'none';
  if (!hasSky && !bits.length) { if (!blank) pen.clearRect(0, 0, wide, high); blank = true; return; }
  blank = false;
  turn++;
  pen.clearRect(0, 0, wide, high);
  const [mx, my] = mouse ?? [-999, -999];
  // Night stars and occasional shooting star
  if (tod === 'night') {
    for (const s of stars) {
      pen.globalAlpha = 0.25 + 0.55 * Math.abs(Math.sin(turn * 0.03 + s.p));
      pen.fillStyle = '#eef5ff';
      pen.fillRect(s.x, s.y, DOT, DOT);
    }
    if (!shoot && turn % 450 === 120) shoot = { x: Math.random() * wide * 0.6, y: Math.random() * high * 0.25, vx: 12, vy: 5, life: 22 };
    if (shoot) {
      pen.globalAlpha = shoot.life / 22;
      pen.fillStyle = '#fff5cc';
      pen.fillRect(snap(shoot.x), snap(shoot.y), DOT * 2, DOT);
      pen.fillRect(snap(shoot.x - shoot.vx), snap(shoot.y - shoot.vy), DOT, DOT);
      shoot.x += shoot.vx; shoot.y += shoot.vy; shoot.life--;
      if (shoot.life <= 0) shoot = null;
    }
    pen.globalAlpha = 1;
  }
  // Occasional wind gusts in autumn / winter
  if (on && (now === 'autumn' || now === 'winter') && turn % 360 === 180) gust = 55;
  const wind = gust > 0 ? Math.sin(gust / 55 * Math.PI) * 2.4 : 0;
  if (gust > 0) gust--;
  // Occasional gentle spring rain
  if (on && now === 'spring' && turn % 600 === 200) rainTimer = 140;
  const raining = rainTimer > 0;
  if (raining) {
    rainTimer--;
    if (turn % 2 === 0 && bits.length < 130) bits.push({ x: Math.random() * wide, y: -8, v: 9 + Math.random() * 4, rain: true, p: 0, s: 0, c: 0 });
  }
  // Regular seasonal / holiday spawning
  if (on && turn % 3 === 0 && bits.length < (now === 'winter' ? Math.min(90, wide / 14) : Math.min(30, wide / 42))) {
    const special = Math.random() < 0.015;
    bits.push(drop(now === 'summer' ? Math.random() * high : -8, special));
  }
  if (hol === 'valentine' && turn % 45 === 0 && bits.length < 110) bits.push({ ...drop(-8), heart: true, v: 1.2 + Math.random() * 0.8 });
  if (hol === 'halloween' && turn % 120 === 0 && bits.length < 110) bits.push({ x: -16, y: 80 + Math.random() * high * 0.4, bat: true, vx: 2.2 + Math.random(), p: Math.random() * 6, c: Math.floor(Math.random() * 2) });
  if (hol === 'newyear' && turn % 140 === 20) burst(80 + Math.random() * (wide - 160), 70 + Math.random() * (high * 0.3), 18, { party: true, colors: ['#ffd75e', '#ff8aa0', '#7ea6ff', '#cff193'] });
  // Update & draw particles
  for (let n = bits.length; n--;) {
    const bit = bits[n], dx = bit.x - mx, dy = bit.y - my, near = Math.hypot(dx, dy) || 1;
    bit.p += .04;
    if (bit.bat) {
      bit.x += bit.vx; bit.y += Math.sin(bit.p * 2.5) * 1.4;
      if (bit.x > wide + 30) { bits.splice(n, 1); continue; }
      const x = snap(bit.x), y = snap(bit.y), flap = (turn >> 2) & 1;
      pen.globalAlpha = 0.7;
      pen.fillStyle = bit.c ? '#2d223c' : '#d8d0ff';
      pen.fillRect(x, y, DOT * 2, DOT);
      pen.fillRect(x - DOT, y + (flap ? -DOT : DOT), DOT, DOT);
      pen.fillRect(x + DOT * 2, y + (flap ? -DOT : DOT), DOT, DOT);
      continue;
    }
    if (bit.rain) {
      bit.y += bit.v; bit.x += wind * 0.6;
      const hit = ledges.find(l => bit.x >= l.x && bit.x <= l.x + l.w && bit.y >= l.y && bit.y <= l.y + 10);
      if (hit) {
        pen.globalAlpha = 0.45; pen.fillStyle = '#9ac8ff';
        pen.fillRect(snap(bit.x) - DOT, snap(hit.y) - DOT, DOT, DOT); pen.fillRect(snap(bit.x) + DOT, snap(hit.y) - DOT, DOT, DOT);
        bits.splice(n, 1); continue;
      }
      if (bit.y > high + 12) { bits.splice(n, 1); continue; }
      pen.globalAlpha = 0.38; pen.fillStyle = '#9ac8ff';
      pen.fillRect(snap(bit.x), snap(bit.y), 2, DOT * 3);
      continue;
    }
    if (near < 70 && !bit.party) {
      if (now === 'summer' && bit.vy === undefined) { bit.s += (-dy / near) * 0.15; bit.y += (dx / near) * 0.25; }
      else { bit.s += dx / near * .5 + swipe * .06; bit.y += dy / near; }
    }
    bit.s *= .9;
    let gone = bit.x < -30 || bit.x > wide + 30 || bit.y > high + 12;
    if (bit.vy !== undefined) { bit.vy += .45; bit.x += bit.vx; bit.y += bit.vy; if (bit.vy > 3 && !bit.party) delete bit.vy; }
    else if (now === 'summer' && !bit.heart) { bit.x += Math.sin(bit.p * 1.3 + bit.c) + bit.s; bit.y += Math.cos(bit.p + bit.c * 2); }
    else {
      bit.x += Math.sin(bit.p + bit.c) * (now === 'winter' ? .7 : 1.6) + bit.s + wind; bit.y += bit.v;
      if ((now === 'winter' || now === 'autumn') && !bit.heart) for (const { x, y, heap, most } of ledges) {
        const at = Math.floor((bit.x - x) / STEP);
        if (!(at in heap) || bit.y < y - heap[at] - 1 || bit.y > y + 6) continue;
        for (let by = -2; by <= 2; by++) if (at + by in heap) heap[at + by] = Math.min(most, heap[at + by] + (now === 'winter' ? .6 : .45) * (1 - Math.abs(by) * .25));
        gone = true;
      }
    }
    if (gone) { bits.splice(n, 1); continue; }
    const x = snap(bit.x), y = snap(bit.y);
    const palette = bit.colors ?? (hol === 'halloween' && now === 'summer' ? ['#ff9d2e', '#a97cff'] : FALLS[now]);
    pen.globalAlpha = bit.party ? 1 : bit.heart ? 0.75 : now === 'summer' ? .2 + .5 * Math.abs(Math.sin(bit.p * 1.6 + bit.c)) : .65;
    pen.fillStyle = bit.heart ? '#ff7a9a' : bit.special && now === 'autumn' ? '#ffd84a' : bit.party ? (bit.colors ?? PARTY)[bit.c % (bit.colors ?? PARTY).length] : palette?.[bit.c % palette.length] ?? flake;
    if (bit.heart) { pen.fillRect(x - DOT, y, DOT, DOT); pen.fillRect(x + DOT, y, DOT, DOT); pen.fillRect(x - DOT, y + DOT, DOT * 3, DOT); pen.fillRect(x, y + DOT * 2, DOT, DOT); }
    else if (bit.party || now === 'winter') { const size = bit.special ? 3 * DOT : bit.big ? 2 * DOT : DOT; pen.fillRect(x, y, size, size); }
    else if (now === 'summer') { pen.fillRect(x, y, DOT, DOT); pen.globalAlpha *= .3; pen.fillRect(x - DOT, y, 3 * DOT, DOT); pen.fillRect(x, y - DOT, DOT, 3 * DOT); }
    else { const flat = Math.sin(bit.p * 1.4 + bit.c) > 0; pen.fillRect(x, y, flat ? 3 * DOT : DOT, DOT); pen.fillRect(x + (flat ? DOT : 0), y + DOT, flat ? DOT : 2 * DOT, DOT); }
  }
  pen.globalAlpha = 1;
  swipe *= .7;
  // Snow heaps (winter) and leaf piles (autumn)
  if (on && (now === 'winter' || now === 'autumn')) {
    for (const { x, y, heap } of ledges) for (let n = 0; n < heap.length; n++) {
      const at = x + n * STEP;
      if (heap[n] > 1 && Math.abs(at - mx) < 20 && my > y - heap[n] - 16 && my < y + 14) { if (turn % 2 && bits.length < 200) burst(at, y - heap[n], 1, { vx: swipe * .4 + (Math.random() - .5) * 3, vy: -2 - Math.random() * 3, big: false }); heap[n] *= .3; }
      heap[n] += (((heap[n - 1] ?? 0) + (heap[n + 1] ?? 0)) / 2 - heap[n]) * .06;
      heap[n] *= now === 'winter' ? .9997 : .9992;
      const tall = snap(heap[n]);
      if (tall) {
        pen.fillStyle = now === 'winter' ? flake : FALLS.autumn[n % FALLS.autumn.length];
        pen.fillRect(at, y - tall, STEP, tall);
      }
    }
  }
  // Holiday icicles on reply ledge corners
  if (hol === 'christmas' && now === 'winter') {
    const reply = ledges.find(l => l.key === 'reply');
    if (reply) {
      pen.fillStyle = '#d9ecffaa';
      for (const [ox, h] of [[2, 9], [6, 6], [reply.w - 8, 9], [reply.w - 4, 6]]) pen.fillRect(snap(reply.x + ox), snap(reply.y + 4), DOT, h);
    }
  }
  // Spring corner sprout grows during long runs
  if (on && now === 'spring' && workStarted) {
    const reply = ledges.find(l => l.key === 'reply');
    if (reply) {
      const secs = (Date.now() - workStarted) / 1000;
      drawSprout(reply, secs > 90 ? 3 : secs > 45 ? 2 : secs > 15 ? 1 : 0);
    }
  }
}

function dress() {
  const still = calm(), wear = season(), tod = timeOfDay(), hol = holiday();
  document.documentElement.dataset.accent = look.accent;
  document.documentElement.dataset.season = still || !look.weather ? 'off' : wear;
  document.documentElement.dataset.tod = still ? 'off' : tod;
  document.documentElement.dataset.holiday = still ? 'none' : hol;
  document.documentElement.dataset.fx = still || !look.uiEffects ? 'off' : 'on';
  if (sky) flake = getComputedStyle(sky).color;
}
function save(changes) {
  const beforeSeason = season(), beforeWeather = look.weather;
  Object.assign(look, changes);
  try { localStorage.setItem('look', JSON.stringify(look)); } catch { /* it lasts until the app closes */ }
  dress();
  if (beforeSeason !== season() || beforeWeather !== look.weather) restart();
  if (sky) show();
}
const spot = () => { const box = document.getElementById('hero')?.getBoundingClientRect(); return box && [box.x + box.width / 2, box.bottom - 8]; };
function poke() {
  const at = spot();
  if (beat - poked < 20) pokeStreak++;
  else pokeStreak = 1;
  poked = beat;
  chime('poke');
  if (!at) return;
  if (pokeStreak >= 5) { party(); pokeStreak = 0; }
  else if (pokeStreak >= 3) burst(...at, 8, { party: true, colors: ['#ffd84a', '#ff8aa0', '#fff3b0'] });
  else burst(...at, 6, look.weather && season() !== 'off' ? {} : { party: true });
}
function party() {
  const at = spot();
  if (at && look.crew) {
    const colors = look.uiEffects ? ACCENT_BURST[look.accent] : PARTY;
    for (let n = 0; n < 40; n++) burst(...at, 1, { party: true, colors, vx: (Math.random() - .5) * 14, vy: -5 - Math.random() * 9 });
  }
}
// Everything rests while the window is minimised. The weather also rests while you are in another window.
function begin(minimised) {
  sky = document.getElementById('sky');
  pen = sky.getContext('2d');
  dress();
  restart();
  document.addEventListener('pointermove', event => { swipe = mouse ? Math.max(-14, Math.min(14, event.clientX - mouse[0])) : 0; mouse = [event.clientX, event.clientY]; });
  document.documentElement.addEventListener('pointerleave', () => { mouse = null; });
  addEventListener('resize', measure);
  matchMedia('(prefers-reduced-motion:reduce)').addEventListener('change', () => { dress(); bits.length = 0; pen.clearRect(0, 0, wide, high); show(); });
  matchMedia('(prefers-color-scheme:dark)').addEventListener('change', dress);
  let away = false;
  setInterval(async () => { away = !document.hasFocus() && await minimised().catch(() => false); }, 1000);
  addEventListener('focus', () => { away = false; });
  setInterval(() => {
    if (away || document.hidden || calm() || !look.crew) return;
    beat++; idleBeats++;
    if (look.fidgets && idleBeats > 80 && idleBeats % 60 === 0 && walk.to === 0) walk.to = 28;
    else if (look.fidgets && idleBeats > 100 && idleBeats % 60 === 30 && walk.to === 28) walk.to = 0;
    walk.at += Math.sign(walk.to - walk.at) * Math.min(4, Math.abs(walk.to - walk.at));
    show();
  }, 130);
  setInterval(() => { if (document.hasFocus() && !calm()) blow(); }, 33);
}
return {
  CREW, SEASONS, ACCENTS, TIMES, HOLIDAYS, ACCESSORIES, look, name, seasonOf, timeOfDayOf, holidayOf, accessoryOf, sayOf,
  doing, sketch, canvas, show, measure, save, poke, party, burstLedge, chime, begin, walk,
};
})();
if (typeof module !== 'undefined') module.exports = Crew;
