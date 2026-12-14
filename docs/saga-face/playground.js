// A full face to drive by hand: emotions as the model or XiaoZhi sends them, and the touch and shake reactions,
// timed as head_pet.h and imu.h time them on the robot.
(function (Saga) {
  "use strict";
  const MOODS = [["Neutral", 0], ["Happy", 1], ["Angry", 2], ["Sad", 3], ["Thinking", 4], ["Tired", 6], ["Asleep", 5]];

  Saga.Playground = class {
    constructor(root) {
      this.canvas = root.querySelector("canvas");
      this.view = new Saga.View(this.canvas);
      this.status = root.querySelector(".status");
      this.toggle = root.querySelector("input[type=checkbox]");
      const buttons = root.querySelector(".buttons");
      for (const [label, mood] of MOODS) buttons.append(this.button(label, () => this.setEmotion(mood)));
      buttons.append(this.button("Pet the head", () => this.pet(), "reaction"));
      buttons.append(this.button("Shake", () => this.shake(), "reaction"));
      this.toggle.addEventListener("change", () => this.rebuild());
      Saga.onDecision(() => this.toggle.checked && this.rebuild());
      this.petUntil = this.restoreAt = this.shakeUntil = 0;
      this.rebuild();
    }

    button(label, onClick, className = "") {
      const button = Object.assign(document.createElement("button"), { textContent: label, className });
      button.addEventListener("click", onClick);
      return button;
    }

    // Swapping the art keeps the current emotion.
    rebuild() {
      const mood = this.face ? this.face.mood : 0, now = performance.now();
      this.face = new Saga.Face(this.toggle.checked ? Saga.artWith(Saga.approved()) : Saga.firmwareArt(), mood, now - 10000);
      this.describe();
    }

    setEmotion(mood) {
      this.face.setEmotion(mood, performance.now());
      this.describe();
    }

    describe() {
      const name = MOODS.find(([, m]) => m === this.face.mood)[0];
      const extra = this.face.mood === 5 ? " · quiet standby, with “Zzz…” only in power save" : "";
      const art = this.toggle.checked ? `with ${Saga.approved().length} approved proposal(s)` : "as on the robot";
      this.status.textContent = `${name}${extra} · ${art}`;
    }

    // Petting: Happy with a heart and blush for 1.5-2.5 s, then the earlier emotion 3 s after the last stroke.
    pet() {
      const now = performance.now();
      if (now >= this.restoreAt) this.before = this.face.mood;
      this.face.setEmotion(1, now);
      this.petStart = now;
      this.petUntil = now + 1500 + Math.random() * 1000;
      this.restoreAt = now + 3000;
      this.describe();
    }

    // Shaking: the eyes hide behind spinning spirals and blush for 4 s.
    shake() {
      const now = performance.now();
      if (now >= this.shakeUntil) this.shakeStart = now;
      this.shakeUntil = now + 4000;
    }

    tick(now) {
      if (this.restoreAt && now >= this.restoreAt) {
        this.restoreAt = 0;
        this.face.setEmotion(this.before, now);
        this.describe();
      }
      const decorations = [], shaking = now < this.shakeUntil;
      if (now < this.petUntil) decorations.push({ name: "heart", rotation: Math.floor((now - this.petStart) / 500) % 2 ? 20 : 15 }, { name: "shy" });
      if (shaking) decorations.push({ name: "dizzy", rotation: -30 * Math.floor((now - this.shakeStart) / 300) }, { name: "shy" });
      this.view.show(this.face.render(now, { eyes: !shaking }), decorations);
    }
  };
})((globalThis.Saga = globalThis.Saga || {}));
