import test from 'node:test';
import assert from 'node:assert/strict';
import { createReview } from './scene-review.mjs';

function plan() {
  return {
    fps: 29.97, frames: 22, width: 320, height: 180,
    zones: { stage: [0, 0, 320, 140], footer: [0, 140, 320, 40] },
    shots: [
      { id: 'move', start: 0, end: 20, goal: 'Align the two pointers',
        anchors: { head: 'stage', label: 'stage', text: 'footer' },
        separate: [['head', 'label']],
        cues: [
          { frame: 8, focus: 'head', expect: { angle: 90, locked: true }, note: 'Pointers coincide' },
          { frame: 8, focus: 'text', expect: { title: 'Ready', error: null }, note: 'Ready displayed' },
        ] },
      { id: 'hold', start: 20, end: 22, goal: 'Hold the result',
        anchors: { text: 'footer' }, cues: [{ frame: 20, focus: 'text', note: 'Readable conclusion' }] },
    ],
  };
}

function evidence(frame) {
  const text = [0, 140, 320, 40];
  return frame >= 20 ? { shot: 'hold', objects: { text } } : {
    shot: 'move', objects: { head: [1, 1, 10, 9], label: [11, 1, 20, 9], text },
    state: { angle: 90, locked: true, title: 'Ready', error: null },
  };
}

function reviewAll(change = () => {}) {
  const p = plan();
  const r = createReview(p);
  for (let f = p.frames - 1; f >= 0; --f) {
    const e = evidence(f);
    const warnings = [];
    change(f, e, warnings);
    r.check(f / p.fps, e, warnings);
  }
  return r;
}

test('samples are sorted, deduplicated, frame accurate and independent of seek order', () => {
  const p = plan();
  const r = createReview(p);
  const frames = [0, 7, 8, 19, 20, 21];
  assert.deepEqual(r.times, frames.map(n => n / p.fps));
  for (const f of [21, 7, 8, 19, 20, 8]) r.check(f / p.fps, evidence(f));
  assert.deepEqual(r.result().missingFrames, [0]);
  assert.equal(r.result().passed, false);
  assert.equal(r.result().checkedFrames, 5);
  r.check(0, { shot: 'move', objects: {} });
  assert.equal(r.result().passed, true);
  assert.equal(r.result().checkedFrames, 6);
  assert.equal(r.result().requiredFrames, 6);
  assert.equal(reviewAll().result().checkedFrames, 22);
});

test('adjacent rectangles and optional absent objects pass, overlapping mid-motion labels fail', () => {
  const r = reviewAll((f, e) => {
    if (f === 5) delete e.objects.label;
    if (f === 6) e.objects.label[0] = 10.9;
  });
  assert.equal(r.result().passed, false);
  const [item] = r.result().issues;
  assert.equal(item.frame, 6);
  assert.equal(item.object, 'head');
  assert.equal(item.code, 'overlap');
  assert.match(item.message, /label/);
  assert.equal(r.result().issues.length, 1);
});

test('wrong shot, missing box, bad coordinates, state drift and warnings are actionable', () => {
  const r = reviewAll((f, e, warnings) => {
    if (f === 1) e.shot = 'hold';
    if (f === 2) e.objects.text[1] = 139;
    if (f === 3) e.objects.head[2] = Infinity;
    if (f === 4) warnings.push({ tag: 'title', overflow: 4 });
    if (f === 8) {
      delete e.objects.head;
      e.state.angle = '90';
      e.state.locked = 1;
      delete e.state.error;
    }
  });
  r.check(1 / plan().fps, { shot: 'hold', objects: {} });
  r.check(1 / plan().fps, evidence(1));
  r.check(5 / plan().fps, undefined);
  const result = JSON.parse(JSON.stringify(r.result()));
  assert.equal(result.checkedFrames, 22);
  assert.deepEqual(result.issues.map(i => i.code), [
    'wrong-shot', 'outside-zone', 'invalid-box', 'layout-warning', 'missing-evidence',
    'missing-focus', 'state-mismatch', 'state-mismatch', 'state-mismatch',
  ]);
  assert.match(result.issues[1].message, /footer/);
  assert.match(result.issues[3].message, /title/);
  assert.equal(result.passed, false);
});

test('a single-frame shot has one required sample, and invalid times cannot satisfy it', () => {
  const p = plan();
  p.shots[1].end = p.frames = 21;
  const r = createReview(p);
  assert.deepEqual(r.times, [0, 7, 8, 19, 20].map(f => f / p.fps));
  for (const t of [-0.001, Infinity, NaN, 21 / p.fps]) assert.throws(() => r.check(t), RangeError);
  assert.equal(r.result().checkedFrames, 0);
});

test('diagnostics are bounded even for repeated full-video violations', () => {
  const p = plan();
  p.frames = p.shots[1].end = 500;
  const r = createReview(p);
  for (let f = 0; f < p.frames; f++) r.check(f / p.fps, evidence(f), ['unsafe clipping']);
  const result = r.result();
  assert.equal(result.issues.length, 100);
  assert.equal(result.truncated, true);
  assert.equal(result.passed, false);
  assert.equal(result.checkedFrames, 500);
});

test('invalid dimensions, shot boundaries, references, cue ranges and expected types fail at planning', () => {
  for (const mutate of [
    p => p.width--, p => p.height = 0, p => p.fps = Infinity, p => p.frames++,
    p => p.shots = [], p => p.zones.stage[0] = -1, p => p.zones.stage[3] = NaN,
    p => p.zones.footer[1]++, p => p.zones.footer[2] = 0, p => p.shots[1].start++,
    p => p.shots[1].start--, p => p.shots[1].id = 'move', p => p.shots[0].goal = ' ',
    p => p.shots[0].anchors.head = 'toString', p => p.shots[0].separate = [['head','missing']],
    p => p.shots[0].separate = [['head','head']], p => p.shots[0].cues = [],
    p => p.shots[0].cues[0].frame = 20, p => p.shots[0].cues[0].frame = 5.2,
    p => p.shots[0].cues[0].note = '', p => p.shots[0].cues[0].focus = 'constructor',
    p => p.shots[0].cues[0].expect = { k: [] }, p => p.shots[0].cues[0].expect = { angle: NaN },
  ]) {
    const p = plan();
    mutate(p);
    assert.throws(() => createReview(p), /Invalid scene plan/, String(mutate));
  }
});
