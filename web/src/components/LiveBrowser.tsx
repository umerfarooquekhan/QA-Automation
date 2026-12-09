import { Keyboard, MonitorPlay, MousePointerClick } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type MouseEvent, type WheelEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/field";
import { Pill } from "@/components/ui/pill";
import { api, type LiveInput } from "@/lib/api";
import { cn } from "@/lib/cn";

const SPECIAL = new Set(["Enter", "Tab", "Backspace", "Delete", "Escape", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End", "PageUp", "PageDown"]);

type Props = {
  liveKey: string;
  active: boolean;            // the agent is running: show the live stream
  interactive: boolean;       // the agent waits for a person: clicks and typing go to the real browser
  label?: string;
  fallbackSrc?: string | null; // picture to show when not active (e.g. a screenshot)
  compact?: boolean;
};

/**
 * The agent's browser, live inside the web app. The browser itself runs without a window on the worker
 * computer; this shows its screen (MJPEG). While the agent waits for a person (OTP, captcha), clicks,
 * typing and scrolling on the picture are sent to the real browser.
 */
const FRAME_EVERY_MS = 250;        // how often the newest picture is asked for while the agent runs
const FRAME_EVERY_HIDDEN_MS = 1500; // when this browser tab is in the background

/**
 * Keeps the newest picture of the live browser. Short requests a few times a second instead of one endless
 * stream: a browser allows only 6 open connections per site, and an endless stream that is replaced (or one
 * Chrome keeps after the picture is gone) eats them until nothing loads any more. An unchanged picture is a
 * tiny 304 answer.
 */
function useLiveFrame(liveKey: string, active: boolean): string | null {
  const [frame, setFrame] = useState<string | null>(null);
  useEffect(() => {
    if (!active) return;
    let stop = false;
    let etag = "";
    const ctrl = new AbortController();
    (async () => {
      while (!stop) {
        try {
          const r = await fetch(api.liveFrameUrl(liveKey), {
            headers: etag ? { "If-None-Match": etag } : {},
            cache: "no-store",
            signal: ctrl.signal,
          });
          if (r.status === 200) {
            etag = r.headers.get("ETag") ?? "";
            const url = URL.createObjectURL(await r.blob());
            setFrame((old) => {
              if (old) setTimeout(() => URL.revokeObjectURL(old), 2000);
              return url;
            });
          } else if (r.status === 404) {
            // the browser of this slot moved on to another test (or is idle): never keep showing the old page
            etag = "";
            setFrame((old) => {
              if (old) setTimeout(() => URL.revokeObjectURL(old), 2000);
              return null;
            });
          }
        } catch {
          if (stop) return;
        }
        await new Promise((res) => setTimeout(res, document.hidden ? FRAME_EVERY_HIDDEN_MS : FRAME_EVERY_MS));
      }
    })();
    return () => {
      stop = true;
      ctrl.abort();
    };
  }, [liveKey, active]);
  useEffect(() => () => setFrame((old) => {
    if (old) URL.revokeObjectURL(old);
    return null;
  }), [liveKey]);
  return frame;
}

export function LiveBrowser({ liveKey, active, interactive, label = "Agent browser", fallbackSrc, compact }: Props) {
  const [failed, setFailed] = useState(false);
  const frame = useLiveFrame(liveKey, active);
  const [error, setError] = useState<string | null>(null);
  const [text, setText] = useState("");
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setFailed(false);
  }, [liveKey, active]);
  useEffect(() => {
    if (interactive) box.current?.focus();
  }, [interactive]);

  const send = useCallback(
    async (body: LiveInput) => {
      try {
        await api.liveInput(liveKey, body);
        setError(null);
      } catch (e) {
        setError((e as Error).message);
      }
    },
    [liveKey],
  );

  const onClick = (e: MouseEvent<HTMLImageElement>) => {
    if (!interactive) return;
    const r = e.currentTarget.getBoundingClientRect();
    send({ type: "click", x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height });
    box.current?.focus();
  };
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (!interactive || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key.length === 1) {
      e.preventDefault();
      send({ type: "type", text: e.key });
    } else if (SPECIAL.has(e.key)) {
      e.preventDefault();
      send({ type: "key", key: e.key });
    }
  };
  const onWheel = (e: WheelEvent<HTMLDivElement>) => {
    if (interactive) send({ type: "scroll", dy: Math.round(e.deltaY) });
  };

  // running: the newest picture; finished: the given picture, else the last live one
  const src = active ? frame : fallbackSrc ?? frame ?? api.liveFrameUrl(liveKey);
  const showImg = Boolean(src) && !(failed && !active);
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-[13px] font-semibold">{label}</span>
        {interactive ? (
          <Pill tone="warn" icon={MousePointerClick}>Your turn: click and type in the picture</Pill>
        ) : active ? (
          <Pill tone="ok" icon={MonitorPlay}>Live</Pill>
        ) : null}
      </div>
      <div
        ref={box}
        tabIndex={interactive ? 0 : -1}
        role={interactive ? "application" : undefined}
        aria-label={interactive ? `${label}: click on the picture and type; your input goes to the agent's browser` : undefined}
        onKeyDown={onKeyDown}
        onWheel={onWheel}
        onPaste={(e) => {
          if (!interactive) return;
          const t = e.clipboardData.getData("text");
          if (t) {
            e.preventDefault();
            send({ type: "type", text: t.slice(0, 500) });
          }
        }}
        className={cn(
          "relative overflow-hidden rounded-[var(--radius-control)] border bg-page",
          interactive ? "cursor-crosshair border-[2px] border-banner-icon" : "border-line",
        )}
      >
        {showImg ? (
          <img
            src={src ?? undefined}
            alt={active ? `Live view of the ${label.toLowerCase()}` : `Last picture of the ${label.toLowerCase()}`}
            onError={() => !active && setFailed(true)}
            onClick={onClick}
            draggable={false}
            className="block w-full select-none"
          />
        ) : null}
        {!showImg ? (
          <div className={cn("flex items-center justify-center px-6 text-center text-[13px] font-semibold text-muted", compact ? "h-[140px]" : "h-[220px]")}>
            {active ? "Starting the browser ..." : "No picture of this browser."}
          </div>
        ) : null}
      </div>
      {interactive ? (
        <div className="flex flex-col gap-2">
          <p className="m-0 text-xs text-muted">
            <Keyboard className="mr-1 inline size-3.5 align-[-2px]" aria-hidden="true" />
            Click a field in the picture, then type on your keyboard. Or send text with the box below.
          </p>
          <form
            className="flex flex-wrap gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (text) send({ type: "type", text });
              setText("");
            }}
          >
            <Input value={text} onChange={(e) => setText(e.target.value)} placeholder="Text to type, e.g. the code" aria-label="Text to type into the agent's browser" className="max-w-xs flex-1" autoComplete="off" />
            <Button type="submit" disabled={!text}>Type it</Button>
            <Button onClick={() => send({ type: "key", key: "Enter" })}>Press Enter</Button>
          </form>
          {error ? <p role="alert" className="m-0 text-xs font-semibold text-danger-fg">{error}</p> : null}
        </div>
      ) : null}
    </div>
  );
}
