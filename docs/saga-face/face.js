// A whole Saga face, eyes and mouth, as the robot composes it on its 320 x 240 screen.
(function (Saga) {
  "use strict";
  const W = 320, H = 240, TILE = 56, STEP = 40;
  Saga.W = W;
  Saga.H = H;
  Saga.MOODS = ["neutral", "happy", "angry", "sad", "thinking", "asleep", "tired"];

  Saga.Face = class {
    constructor(art, mood = 0, now = 0) {
      this.art = art;
      this.mood = mood;
      this.lines = [true, false].map((left) => Saga.settled(art, mood, left, now));
      this.mouth = new Saga.MouthMotion(Saga.mouthGoal(art.mouthLooks, mood));
      this.stepped = now;
    }

    setEmotion(mood, now) {
      if (mood === this.mood) return;
      if (Saga.MOODS[mood] === "asleep") {
        this.mouth = new Saga.MouthMotion(Saga.mouthGoal(this.art.mouthLooks, mood));
        this.stepped = now;
      } else {
        this.stepMouth(now);
      }
      this.lines = this.lines.map((line, i) => Saga.change(this.art, line, mood, i === 0, now));
      this.mood = mood;
    }

    // The closed mouth eases toward its mood on the robot's spring, 40 ms at a time.
    stepMouth(now) {
      const goal = Saga.mouthGoal(this.art.mouthLooks, this.mood);
      const y = goal.y, start = this.lines[0].cutStart + Saga.CUT;
      for (; this.stepped + STEP <= now; this.stepped += STEP) {
        goal.y = y - Saga.sleepLift(this.mood, this.stepped - start) / this.art.scale;
        this.mouth.step(goal, Saga.MouthMotion.kRest, STEP / 1000);
      }
    }

    // Coverage, 0..255, for every pixel of the screen. Shaking the robot hides its eyes.
    render(now, { eyes = true } = {}) {
      const screen = new Uint8Array(W * H);
      const art = this.art, S = art.scale;
      if (eyes) [true, false].forEach((left, i) => {
        const frame = Saga.sample(art, this.lines[i], left, now);
        const c = Saga.center(art, this.lines[i], left, now);
        const tile = new Uint8Array(TILE * TILE);
        Saga.draw(art, frame, tile, TILE);
        const x0 = Math.trunc(c.x) - TILE / 2, y0 = Math.trunc(c.y) - TILE / 2;
        for (let y = 0; y < TILE; y++)
          for (let x = 0; x < TILE; x++) {
            const k = (y0 + y) * W + x0 + x;
            screen[k] = Math.max(screen[k], tile[y * TILE + x]);
          }
      });
      this.stepMouth(now);
      Saga.fill(Saga.mouthOutline(this.mouth.pose, { x: 160, y: 120 + 26 * S }, S), screen, W, H);
      return screen;
    }
  };
})((globalThis.Saga = globalThis.Saga || {}));
