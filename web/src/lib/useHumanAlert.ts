import { useEffect } from "react";

/* When a run waits for a person (captcha, one-time code, bot check), make it noticeable even when this tab is
   not the one being looked at: a system notification, a short sound, and a blinking tab title. Everything stops
   as soon as the step is done. Browsers allow notifications only after the person agrees once, and sound only
   after a click on the page, so both are asked for on the first click. */

let asked = false;
function askOnFirstClick() {
  if (asked || typeof window === "undefined" || !("Notification" in window)) return;
  asked = true;
  const ask = () => {
    if (Notification.permission === "default") void Notification.requestPermission().catch(() => undefined);
    window.removeEventListener("pointerdown", ask);
  };
  window.addEventListener("pointerdown", ask);
}

function beep() {
  try {
    const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctx) return;
    const ctx = new Ctx();
    [0, 0.25].forEach((t) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.frequency.value = 880;
      gain.gain.setValueAtTime(0.0001, ctx.currentTime + t);
      gain.gain.exponentialRampToValueAtTime(0.2, ctx.currentTime + t + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + t + 0.18);
      osc.connect(gain).connect(ctx.destination);
      osc.start(ctx.currentTime + t);
      osc.stop(ctx.currentTime + t + 0.2);
    });
    window.setTimeout(() => void ctx.close().catch(() => undefined), 800);
  } catch {
    /* no sound available: the notification and the title still work */
  }
}

/** key: anything that identifies this waiting step (null = nothing waits). */
export function useHumanAlert(key: string | null, what: string) {
  useEffect(() => askOnFirstClick(), []);
  useEffect(() => {
    if (!key) return;
    beep();
    let note: Notification | null = null;
    try {
      if ("Notification" in window && Notification.permission === "granted") {
        note = new Notification("Proofrun needs your help", { body: what, tag: key, requireInteraction: true });
        note.onclick = () => { window.focus(); note?.close(); };
      }
    } catch {
      note = null;
    }
    const original = document.title;
    let on = false;
    const blink = window.setInterval(() => {
      on = !on;
      document.title = on ? "(!) Help needed - Proofrun" : original;
    }, 1000);
    const again = window.setInterval(() => { if (document.hidden) beep(); }, 60_000);   // still waiting: remind
    return () => {
      window.clearInterval(blink);
      window.clearInterval(again);
      document.title = original;
      note?.close();
    };
  }, [key, what]);
}
