// Saga's eyes, ported from firmware/main/stackchan/avatar/skins/saga/eye_art.cpp. Saga.firmwareArt() is the robot's
// art as it is now; proposals change a copy of it.
(function (Saga) {
  "use strict";
  const C = (...pts) => ({ segments: (pts.length - 1) / 3, points: pts.map(([x, y]) => ({ x, y })) });
  // Each contour starts at the outer corner, +x toward the nose, then three control points per cubic segment.
  Saga.CONTOURS = {
    neutral: C([-16, 1], [-16, -9], [-11, -17], [-1, -17], [9, -18], [16, -11], [16, 0], [17, 10], [10, 17], [1, 17], [-10, 18], [-16, 11], [-16, 1]),
    happy: C([-22, 4], [-22, -2], [-15, -14], [-5, -16], [6, -18], [16, -9], [19, 1], [20, 6], [17, 8], [14, 4], [7, -4], [0, -10], [-8, -6], [-15, -4], [-20, 9], [-22, 4]),
    angry: C([-19, -12], [-19, -15], [-12, -13], [-3, -9], [5, -5], [12, -1], [18, 0], [18, 8], [10, 13], [1, 13], [-11, 13], [-19, 4], [-19, -12]),
    sad: C([-17, 3], [-16, -1], [-7, 0], [0, -6], [6, -11], [9, -15], [13, -14], [18, -11], [18, 8], [7, 15], [-5, 22], [-20, 14], [-17, 3]),
    tired: C([-17, 13], [-13, 9.5], [-6, 7.5], [1, 7.2], [8, 7], [13, 7], [16, 9.5], [17.5, 12.5], [10, 16.5], [1, 16.5], [-8, 16.5], [-15, 16], [-17, 13]),
    curious: C([-16, 0], [-16, -11], [-10, -18], [0, -18], [10, -18], [16, -10], [16, 0], [16, 11], [9, 17], [0, 17], [-10, 17], [-16, 11], [-16, 0]),
    squint: C([-18, -1], [-16, -8], [-9, -9], [-1, -9], [8, -9], [13, -8], [17, -6], [18, 3], [12, 12], [2, 13], [-9, 14], [-18, 8], [-18, -1]),
    happyGesture: C([-21, 3], [-20, -3], [-14, -13], [-5, -15], [5, -17], [14, -9], [17, -1], [19, 4], [16, 6], [13, 3], [6, -4], [0, -11], [-8, -9], [-15, -7], [-19, 6], [-21, 3]),
    sadGesture: C([-17, 3], [-16, -1], [-7, 0], [0, -6], [6, -11], [9, -15], [13, -14], [18, -11], [18, 6], [7, 11.5], [-5, 18], [-20, 12], [-17, 3]),
    tiredShut: C([-17, 13], [-13, 14], [-6, 14.5], [1, 14.2], [8, 14], [13, 13], [16, 11.5], [17.5, 12.5], [10, 16.5], [1, 16.5], [-8, 16.5], [-15, 16], [-17, 13]),
    shut: C([-17, 3], [-13, 7], [-7, 9.5], [0, 9.5], [7, 9.5], [13, 7.5], [16.5, 4], [15, 10], [9, 14.5], [0, 14.5], [-9, 14.5], [-15, 10], [-17, 3]),
  };
  Saga.contour = C;

  const L = (rest, gesture, spacing, level, pupilX, pupilY, rx, ry) => ({ rest, gesture, spacing, level, pupilX, pupilY, rx, ry });
  Saga.firmwareArt = () => ({
    contours: { ...Saga.CONTOURS },
    // In avatar::Emotion's order: Neutral, Happy, Angry, Sad, Thinking (left eye), Asleep, Tired.
    looks: [
      L("neutral", "neutral", 60, 99, 1.2, 0, 10, 11.6), L("happy", "happyGesture", 55, 98, 1, -5, 7.2, 5.8),
      L("angry", "angry", 52, 102, 4.5, 1, 6.1, 7.6), L("sad", "sadGesture", 59, 101, 2.8, 6.4, 9.3, 10.2),
      L("squint", "squint", 60, 99, 0, 0, 6.8, 6.9), L("tired", "shut", 59, 101, 0.5, 9.5, 7.2, 6.2),
      L("tired", "tiredShut", 59, 101, 0.5, 9.5, 7.2, 6.2),
    ],
    curious: L("curious", "curious", 59, 94, 0, 0, 8.3, 9.1), // Thinking's right eye
    mouthLooks: Saga.MOUTH_LOOKS.map((look) => look.slice()),
    // Neutral's blinks: the gap after each, in ms, and whether it is a double. Repeats every 84 s.
    blinks: [[3520, false], [6480, true], [6960, false], [5960, false], [4920, false], [5400, false], [4400, true], [4880, false],
      [3840, false], [6800, false], [3320, false], [6280, false], [5240, false], [5760, true], [4720, false], [5240, false]],
    scale: 1.2, // the whole face, about the screen's centre
  });

  const NEUTRAL = 0, HAPPY = 1, SAD = 3, THINKING = 4, ASLEEP = 5, TIRED = 6;
  const STEP = 40, CLOSE = 80, OPEN = 120, RELEASE = 160;
  Saga.SWAP = 100;
  Saga.CUT = 280;
  const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), hi);
  const ease = (t) => ((t = clamp(t, 0, 1)), t * t * (3 - 2 * t));
  const inverseEase = (y) => 0.5 - Math.sin(Math.asin(clamp(1 - 2 * y, -1, 1)) / 3);
  const pulse = (t, close, reopen, release) => ease(t / close) * (1 - ease((t - reopen) / release));
  const steps = (ms) => (ms < 0 ? -1 : Math.trunc(ms / STEP) * STEP);
  const byte = (u) => Math.trunc(u * 255 + 0.5);
  const drowsy = (mood) => mood === ASLEEP || mood === TIRED;
  const breath = (t) => t <= 1200 ? 0 : (1 - Math.cos((2 * Math.PI * ((t - 1200) % 4200)) / 4200)) / 2;
  Saga.sleepLift = (mood, t) => mood === ASLEEP ? 8 * breath(t) : 0;

  const lookFor = (art, mood, left) => (mood === THINKING && !left ? art.curious : art.looks[mood]);

  function neutralBlink(art, t) {
    if (t < 5200) return 0;
    let phase = (t - 5200) % art.blinks.reduce((sum, [gap]) => sum + gap, 0);
    for (const [gap, twice] of art.blinks) {
      if (phase < gap) return Math.max(pulse(phase, CLOSE, OPEN, RELEASE), twice ? pulse(phase - 400, CLOSE, OPEN, RELEASE) : 0);
      phase -= gap;
    }
    return 0;
  }

  // What a look does by itself, t ms after it settled. Before that (t < 0) it rests.
  function own(art, mood, left, t) {
    const m = { gesture: 0, blink: 0, wander: false, gazeX: 0, gazeY: 0 };
    if (mood === THINKING) {
      const phase = t < 0 ? 0 : t % 3600;
      const k = ease((phase - 1400) / 400) * (1 - ease((phase - 2800) / 400));
      Object.assign(m, { wander: true, gazeX: -6.7 + k * 5.2, gazeY: -4.8 - k * 1.4 });
      m.blink = t < 0 ? 0 : pulse(phase - 1400, CLOSE, OPEN, RELEASE);
      return m;
    }
    if (t < 0) return m;
    const lag = left ? 0 : 115;
    if (mood === NEUTRAL) m.blink = neutralBlink(art, t);
    if (mood === HAPPY) m.gesture = pulse(t, 180, 255, 340);
    if (mood === SAD) {
      const dt = Math.max(0, t - (left ? 0 : 35)), wave = Math.sin((3.14159265 * dt) / 245);
      m.gesture = wave * wave * (1 - ease((dt - 110) / 570));
    }
    if (mood === TIRED) m.gesture = t < 5000 ? pulse(t - lag, 620, 850, 530) : 0.62 * pulse(((t - 5000) % 7000) - lag, 1400, 1650, 220);
    if (mood === ASLEEP) {
      m.gesture = ease((t - lag) / 900) - 0.16 * breath(t);
    }
    return m;
  }

  function place(art, mood, left) {
    const look = lookFor(art, mood, left), s = art.scale;
    return { x: 160 + (left ? -1 : 1) * look.spacing * s, y: 120 + (look.level - 120) * s + (drowsy(mood) && left ? 1 : 0) };
  }

  Saga.settled = (art, mood, left, start) => ({ from: mood, to: mood, fromStart: start, cutStart: start - Saga.CUT, place: place(art, mood, left) });

  Saga.sample = function (art, line, left, now, weight = 100, gazeX = 0, gazeY = 0) {
    const since = steps(now - line.cutStart);
    let mood = line.to, t = since - Saga.CUT, cut = 0;
    if (since < Saga.CUT) {
      cut = pulse(since, CLOSE, OPEN, RELEASE);
      if (since < Saga.SWAP) {
        mood = line.from;
        t = steps(now - line.fromStart);
      }
    }
    const m = own(art, mood, left, t);
    const blink = Math.max(cut, m.blink, 1 - clamp(weight, 0, 100) / 100);
    return { emotion: mood, left, gesture: byte(m.gesture), blink: byte(blink), gazeX: m.wander ? m.gazeX : gazeX, gazeY: m.wander ? m.gazeY : gazeY };
  };

  Saga.center = function (art, line, left, now) {
    const to = place(art, line.to, left), since = steps(now - line.cutStart), k = ease(since / Saga.CUT);
    return { x: line.place.x + k * (to.x - line.place.x), y: line.place.y + k * (to.y - line.place.y) - Saga.sleepLift(line.to, since - Saga.CUT) };
  };

  Saga.change = function (art, line, mood, left, now) {
    const swapped = steps(now - line.cutStart) >= Saga.SWAP;
    const shown = Saga.sample(art, line, left, now);
    const closing = Math.ceil((CLOSE * inverseEase(shown.blink / 255)) / STEP - 0.01) * STEP;
    return { from: shown.emotion, to: mood, fromStart: swapped ? line.cutStart + Saga.CUT : line.fromStart, cutStart: now - closing, place: Saga.center(art, line, left, now) };
  };

  // One pixel of antialiasing at the ellipse edge.
  const ellipse = (dx, dy, rx, ry) => clamp(0.5 + (1 - (dx / rx) ** 2 - (dy / ry) ** 2) * Math.min(rx, ry) * 0.5, 0, 1);

  Saga.draw = function (art, frame, pixels, tile) {
    const look = lookFor(art, frame.emotion, frame.left), rest = art.contours[look.rest], toward = art.contours[look.gesture];
    const sleepy = drowsy(frame.emotion), S = art.scale;
    const gesture = frame.gesture / 255, blink = frame.blink / 255;
    const scale = frame.emotion === SAD ? 0.9 : 1;
    const sx = (frame.left ? scale : -scale) * S, sy = (sleepy && frame.left ? 0.9 : scale) * S;
    const lift = (frame.emotion === HAPPY ? -2.5 * gesture : 0) * S, origin = tile / 2;
    const knots = rest.points.map((a, i) => {
      const b = toward.points[i];
      return { x: a.x + gesture * (b.x - a.x), y: a.y + gesture * (b.y - a.y) };
    });
    const outline = [];
    for (let seg = 0; seg < rest.segments; ++seg) {
      const p = knots.slice(seg * 3, seg * 3 + 4);
      for (let i = 0; i < 7; ++i) {
        const t = i / 7, s = 1 - t, a = s * s * s, b = 3 * s * s * t, c = 3 * s * t * t, d = t * t * t;
        const x = a * p[0].x + b * p[1].x + c * p[2].x + d * p[3].x;
        let y = a * p[0].y + b * p[1].y + c * p[2].y + d * p[3].y;
        y += blink * (6 - 0.008 * x * x - 0.91 * y); // a blink ends as a slim curved lid
        outline.push({ x: origin + sx * x, y: origin + sy * y + lift });
      }
    }
    const box = Saga.fill(outline, pixels, tile, tile);
    if (frame.emotion === HAPPY) return box; // clean ^ ^ arcs
    const travel = sleepy ? -4 : 0;
    const px = origin + sx * look.pupilX + frame.gazeX * S;
    const py = origin + sy * (look.pupilY + travel * gesture) + lift + frame.gazeY * S;
    const rx = scale * look.rx * S, ry = sy * look.ry;
    const glint = scale * (sleepy ? 1.35 : 1.9) * S;
    // Asleep, the pupil goes as the lids sink, before they are low enough for a breath to bring it back.
    const visibility = frame.emotion === ASLEEP ? 1 - ease((Math.max(blink, gesture) - 0.5) / 0.3) : 1 - ease((blink - 0.7) / 0.3);
    if (visibility <= 0) return box;
    for (let y = box.top; y < box.bottom; ++y) {
      for (let x = box.left; x < box.right; ++x) {
        const k = y * tile + x, dx = x + 0.5 - px, dy = y + 0.5 - py;
        if (!pixels[k] || Math.abs(dx) > rx + 1 || Math.abs(dy) > ry + 1) continue;
        const pupil = ellipse(dx, dy, rx, ry);
        const light = ellipse(dx + 0.34 * rx, dy + 0.35 * ry, glint, glint);
        pixels[k] = Math.trunc(pixels[k] * (1 - visibility * pupil * (1 - light)) + 0.5);
      }
    }
    return box;
  };
})((globalThis.Saga = globalThis.Saga || {}));
