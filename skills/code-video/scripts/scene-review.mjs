// Frame numbers and rectangles are zero-based, half-open ranges in source pixels.
const LIMIT = 100;
const record = x => x !== null && typeof x === 'object' && !Array.isArray(x);
const text = x => typeof x === 'string' && x.trim().length > 0;
const scalar = x => x === null || ['string', 'boolean'].includes(typeof x) || Number.isFinite(x);
const rect = r => Array.isArray(r) && r.length === 4 && [...r].every(Number.isFinite) && r[2] > 0 && r[3] > 0;
const inside = ([x,y,w,h], [X,Y,W,H]) => x >= X && y >= Y && x + w <= X + W && y + h <= Y + H;
const overlaps = ([x,y,w,h], [X,Y,W,H]) => x < X + W && X < x + w && y < Y + H && Y < y + h;

function requirePlan(ok, message) {
  if (!ok) throw new Error(`Invalid scene plan: ${message}`);
}

function describe(value) {
  try { return (JSON.stringify(value) ?? 'missing').slice(0, 240); }
  catch { return 'unserializable'; }
}

export function createReview(plan) {
  requirePlan(record(plan), 'expected an object');
  const { fps, frames, width, height, zones, shots } = plan;
  requirePlan(Number.isFinite(fps) && fps > 0, 'fps must be positive and finite');
  requirePlan(Number.isSafeInteger(frames) && frames > 0 && Number.isFinite(frames / fps), 'invalid frames or duration');
  requirePlan([width, height].every(n => Number.isSafeInteger(n) && n > 0 && n % 2 === 0),
    'width and height must be positive even integers');
  requirePlan(record(zones), 'zones must map names to rectangles');
  for (const [name, box] of Object.entries(zones)) {
    requirePlan(text(name) && rect(box) && inside(box, [0, 0, width, height]), `invalid zone ${name}`);
  }
  requirePlan(Array.isArray(shots) && shots.length, 'shots must be a non-empty array');

  const ids = new Set();
  const samples = new Set();
  const cuesAt = new Map();
  let next = 0;
  for (const shot of shots) {
    requirePlan(record(shot) && text(shot.id) && !ids.has(shot.id), `missing or duplicate shot id at frame ${next}`);
    const { id, start, end, goal, anchors, separate = [], cues } = shot;
    ids.add(id);
    requirePlan(start === next && Number.isSafeInteger(end) && end > start && end <= frames,
      `${id} must start at frame ${next} and end in (${next}, ${frames}]`);
    requirePlan(text(goal) && record(anchors), `${id} needs a goal and anchors`);
    const known = name => text(name) && Object.hasOwn(anchors, name);
    for (const [name, zone] of Object.entries(anchors)) {
      requirePlan(text(name) && text(zone) && Object.hasOwn(zones, zone), `${id} invalid anchor ${name} or zone ${zone}`);
    }
    requirePlan(Array.isArray(separate) && separate.every(pair => Array.isArray(pair) && pair.length === 2 &&
      known(pair[0]) && known(pair[1]) && pair[0] !== pair[1]), `${id} separate requires pairs of distinct anchors`);
    requirePlan(Array.isArray(cues) && cues.length, `${id} needs at least one cue`);
    for (const cue of cues) {
      requirePlan(record(cue) && Number.isSafeInteger(cue.frame) && cue.frame >= start && cue.frame < end &&
        known(cue.focus) && text(cue.note), `${id} cue needs an in-shot frame, declared focus and visible outcome note`);
      if (cue.expect !== undefined)
        requirePlan(record(cue.expect) && Object.entries(cue.expect).every(([k,v]) => text(k) && scalar(v)),
          `${id} frame ${cue.frame} expect requires named JSON scalar values`);
      if (!cuesAt.has(cue.frame)) cuesAt.set(cue.frame, []);
      cuesAt.get(cue.frame).push(cue);
      samples.add(cue.frame);
    }
    samples.add(start);
    samples.add(Math.min(end - 1, start + Math.round((end - start) * 0.35)));
    samples.add(end - 1);
    next = end;
  }
  requirePlan(next === frames, `shots end at ${next} but frames is ${frames}`);

  const required = [...samples].sort((a,b) => a - b);
  const checked = new Set();
  const issues = new Map();
  let truncated = false;

  // Workers render out of order. Re-check repeated seeks without duplicating diagnostics.
  function check(t, evidence, warnings = []) {
    const frame = Number.isFinite(t) ? Math.round(t * fps) : NaN;
    if (!(t >= 0 && frame >= 0 && frame < frames))
      throw new RangeError(`Review time outside plan: ${t}`);
    checked.add(frame);
    let lo = 0, hi = shots.length - 1;
    while (lo < hi) {
      const mid = Math.floor((lo + hi) / 2);
      if (frame < shots[mid].end) hi = mid;
      else lo = mid + 1;
    }
    const { id, anchors, separate = [] } = shots[lo];
    function report(code, object, message) {
      const issue = { frame, shot: id, object, code, message };
      const key = JSON.stringify(issue);
      if (issues.has(key)) return;
      if (issues.size < LIMIT) issues.set(key, issue);
      else truncated = true;
    }
    if (!Array.isArray(warnings) || warnings.length)
      report('layout-warning', null, `Check __layoutWarnings: ${describe(warnings)}`);
    if (!record(evidence) || !record(evidence.objects))
      return report('missing-evidence', null, 'Set __frameEvidence with shot and objects on each draw');
    if (evidence.shot !== id)
      return report('wrong-shot', null, `Expected ${id}, got ${describe(evidence.shot)}`);

    const { objects, state } = evidence;
    for (const [name, zone] of Object.entries(anchors)) {
      if (!Object.hasOwn(objects, name)) continue;
      const box = objects[name];
      if (!rect(box)) report('invalid-box', name, `Expected finite [x,y,w,h] with positive size, got ${describe(box)}`);
      else if (!inside(box, zones[zone]))
        report('outside-zone', name, `Box ${describe(box)} exceeds ${zone} ${describe(zones[zone])}`);
    }
    for (const [a,b] of separate) {
      const A = objects[a], B = objects[b];
      if (rect(A) && rect(B) && overlaps(A, B))
        report('overlap', a, `Box ${describe(A)} overlaps ${b} ${describe(B)}`);
    }
    for (const cue of cuesAt.get(frame) ?? []) {
      if (!Object.hasOwn(objects, cue.focus))
        report('missing-focus', cue.focus, `Show target for cue: ${cue.note}`);
      for (const [name, value] of Object.entries(cue.expect ?? {})) {
        const actual = record(state) && Object.hasOwn(state, name) ? state[name] : undefined;
        if (actual !== value)
          report('state-mismatch', cue.focus, `${name}: expected ${describe(value)}, got ${describe(actual)} (${cue.note})`);
      }
    }
  }

  function result() {
    const missing = required.filter(f => !checked.has(f));
    const entries = [...issues.values()].sort((a,b) => a.frame - b.frame);
    const missingFrames = missing.slice(0, LIMIT);
    for (const frame of missingFrames) {
      if (entries.length >= LIMIT) break;
      entries.push({ frame, shot: shots.find(s => frame < s.end).id, object: null,
        code: 'missing-sample', message: `Render frame ${frame} at ${frame / fps}s` });
    }
    return {
      passed: !issues.size && !missing.length, checkedFrames: checked.size, requiredFrames: required.length,
      missingFrames, missingCount: missing.length, issues: entries, truncated: truncated || issues.size + missing.length > LIMIT,
    };
  }
  return { times: required.map(f => f / fps), check, result };
}
