/*
 * Spotify Panel: Spotify in Quick Access, like the PS5's music card.
 * The handheld is a Spotify Connect speaker (go-librespot, run by the backend); this panel shows
 * what's playing and controls it, and starts your playlists, albums and artists.
 *
 * Drawn in the Nightgrid Dossier language ("Light, on record."): ink and paper, 1px hairlines with
 * crosshair corners, radius 0, no glow, mono data, a serif title, and Signal red for at most three
 * marks (the on-air dot, a liked track, the focused primary button via the theme). Every colour and
 * font goes through the --ng-* skin contract, with Dossier values as the fallbacks, so another
 * theme can still re-skin it. Nothing animates.
 */
import {
  ButtonItem, DialogButton, Field, Focusable, PanelSection, PanelSectionRow, SliderField, TextField, ToggleField,
} from "@decky/ui";
import { addEventListener, definePlugin, removeEventListener, toaster, useQuickAccessVisible } from "@decky/api";
import { CSSProperties, ReactNode, useEffect, useRef, useState } from "react";
import {
  FaHeart, FaPause, FaPlay, FaRandom, FaRedo, FaRegHeart, FaSpotify, FaStepBackward, FaStepForward,
} from "react-icons/fa";
import * as be from "./backend";
import type { Devices, Item, PairCode, Prefs, Status, Summary, Update } from "./backend";
import { Qr } from "./qr";
import { sectionFactory } from "./section";

const Section = sectionFactory("spotify-panel");
const VERSION = "0.2.0";
const LIBRESPOT = "go-librespot 0.10.7";
const KEY_FILE = "~/homebrew/settings/Spotify Panel/soloist.key";

// ---------------------------------------------------------------- Dossier tokens

const C = {
  ink0: "var(--ng-bg-0, #050506)",
  ink1: "var(--ng-bg-1, #0B0B0D)",
  ink2: "var(--ng-bg-2, #131316)",
  rule: "var(--dz-rule, #3A3A40)",
  faint: "var(--ng-line, #222226)",
  paper: "var(--ng-text-0, #ECEAE5)",
  paper2: "var(--ng-text-1, #9A9893)",
  paper3: "var(--dz-paper-3, #5E5C58)",
  signal: "var(--dz-signal, var(--ng-danger, #E3263C))",
};
const MONO = "var(--ng-font-mono, var(--dz-font-mono, 'JetBrains Mono', ui-monospace, monospace))";
const SERIF = "var(--ng-font-display, var(--dz-font-display, 'Instrument Serif', Georgia, serif))";

const mono: CSSProperties = { fontFamily: MONO, fontVariantNumeric: "tabular-nums" };
const label: CSSProperties = { ...mono, fontSize: "10px", letterSpacing: "0.12em", textTransform: "uppercase", color: C.paper2 };
const note: CSSProperties = { fontSize: "12px", lineHeight: "17px", color: C.paper2, whiteSpace: "normal" };
// Dossier marks: diagonal hatch = empty/reserved, "+" crosshairs at the four corners of a record.
const hatch = `var(--dz-hatch, repeating-linear-gradient(135deg, transparent 0 5px, rgba(94,92,88,.38) 5px 6px))`;
const PLUS = `url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='9' height='9'%3E%3Cpath d='M4.5 0v9M0 4.5h9' stroke='%235E5C58' stroke-width='1'/%3E%3C/svg%3E")`;
const ticks = `var(--dz-ticks, ${PLUS}, ${PLUS}, ${PLUS}, ${PLUS})`;
const ticksPos = "var(--dz-ticks-pos, left 4px top 4px, right 4px top 4px, left 4px bottom 4px, right 4px bottom 4px)";

/** A record: hairline frame with "+" crosshairs in the corners, optionally hatched (nothing on it). */
function Frame({ children, hatched, pad = 14 }: { children: ReactNode; hatched?: boolean; pad?: number }) {
  return (
    <div style={{
      border: `1px solid ${C.rule}`, padding: `${pad}px ${pad + 2}px`,
      backgroundColor: C.ink1,
      backgroundImage: hatched ? `${ticks}, ${hatch}` : ticks,
      backgroundPosition: hatched ? `${ticksPos}, 0 0` : ticksPos,
      backgroundSize: hatched ? "9px 9px, 9px 9px, 9px 9px, 9px 9px, auto" : "9px 9px",
      backgroundRepeat: "no-repeat",
    }}>
      {children}
    </div>
  );
}

function Tag({ children, live }: { children: ReactNode; live?: boolean }) {
  return (
    <span style={{ ...label, display: "inline-flex", alignItems: "center", gap: "6px" }}>
      {live && <span style={{ width: "6px", height: "6px", background: C.signal, display: "inline-block" }} />}
      {children}
    </span>
  );
}

function Row({ children }: { children: ReactNode }) {
  return <PanelSectionRow>{children}</PanelSectionRow>;
}

function Note({ children, tone }: { children: ReactNode; tone?: "signal" }) {
  return <Row><div style={{ ...note, color: tone ? C.signal : C.paper2, padding: "2px 0 6px" }}>{children}</div></Row>;
}

/** Cover art: mono by default, the Dossier way; colour is a setting. */
function Art({ src, size }: { src?: string | null; size: number }) {
  return (
    <div style={{ width: `${size}px`, height: `${size}px`, flexShrink: 0, border: `1px solid ${C.rule}`, background: C.ink0, backgroundImage: hatch }}>
      {src && <img src={src} width={size} height={size} loading="lazy"
        style={{ display: "block", objectFit: "cover", filter: M.prefs.colourArt ? "none" : "grayscale(1) contrast(1.06)" }} />}
    </div>
  );
}

function clock(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

// ---------------------------------------------------------------- module state
// Steam remounts the panel whenever Quick Access opens, so state lives here and the backend
// pushes changes (sp_update events from Soloist's WebSocket and the helper's; nothing polls).

interface Model {
  loaded: boolean;
  summary: Summary;
  prefs: Prefs;
  status: Status | null;
  statusAt: number;
  devices: Devices | null;
  deviceName: string;
  keyPage: string;
  liked: Record<string, boolean>;
  libs: Partial<Record<"playlists" | "albums" | "artists", Item[] | "loading" | { error: string }>>;
  busy: string | null;
}

const M: Model = {
  loaded: false,
  summary: {
    hasKey: false, installed: false, download: null, running: false, paired: false, pairedBefore: false,
    account: null, helper: false, signingIn: false, error: null, libraryError: null,
  },
  prefs: { autostart: true, deviceName: "", toasts: true, pauseOnSleep: true, colourArt: false },
  status: null, statusAt: 0, devices: null, deviceName: "", keyPage: "https://developer.spotify.com/dashboard/soloist",
  liked: {}, libs: {}, busy: null,
};
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((f) => f());

function useModel(): Model {
  const [, force] = useState(0);
  useEffect(() => {
    const f = () => force((n) => n + 1);
    listeners.add(f);
    return () => { listeners.delete(f); };
  }, []);
  return M;
}

async function load() {
  const r = await be.getState();
  if (!r.ok) { M.summary = { ...M.summary, error: r.error }; emit(); return; }
  const { prefs, status, devices, deviceName, keyPage, downloadsPage: _d, ok: _o, ...summary } = r;
  M.summary = summary as Summary;
  M.prefs = prefs; M.status = status; M.statusAt = Date.now(); M.devices = devices; M.deviceName = deviceName; M.keyPage = keyPage;
  M.loaded = true;
  emit();
}

function fail(title: string, r: { ok: boolean }) {
  if (!r.ok) toaster.toast({ title, body: (r as any).error ?? "Something went wrong" });
  return r.ok;
}

async function act(a: be.Action, v?: number | boolean | string | null) {
  fail("Spotify", await be.player(a, v ?? null));
}

async function checkLiked(uri: string | undefined) {
  if (!uri || uri in M.liked) return;
  const r = await be.liked(uri);
  if (r.ok && r.liked !== null) { M.liked[uri] = r.liked; emit(); }
}

async function toggleLike(uri: string) {
  const next = !M.liked[uri];
  M.liked[uri] = next; emit();
  if (!fail("Couldn't change Liked Songs", await be.setLiked(uri, next))) { M.liked[uri] = !next; emit(); }
}

async function playUri(uri: string, name: string, shuffle: boolean) {
  M.busy = uri; emit();
  const ok = fail(`Couldn't play ${name}`, await be.play(uri, shuffle));
  M.busy = null; emit();
  return ok;
}

async function openLib(kind: "playlists" | "albums" | "artists", force = false) {
  const cur = M.libs[kind];
  if (!force && (Array.isArray(cur) || cur === "loading")) return;
  M.libs[kind] = "loading"; emit();
  const r = await be.library(kind);
  M.libs[kind] = r.ok ? r.items : { error: r.error };
  emit();
}

// ---------------------------------------------------------------- sign-in

function SignIn() {
  const [code, setCode] = useState<PairCode | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [active, setActive] = useState(M.summary.signingIn);

  useEffect(() => {
    if (!active) return;
    let live = true;
    const tick = async () => {
      const r = await be.signinPoll();
      if (!live) return;
      if (!r.ok) { setErr(r.error); return; }
      if (r.account) {
        toaster.toast({ title: "Spotify", body: "Signed in. Your library is here now." });
        await load();
        return;
      }
      setCode(r.code); setErr(r.error && !r.code ? r.error : null);
    };
    tick();
    const t = setInterval(tick, 2000);
    return () => { live = false; clearInterval(t); };
  }, [active]);

  const start = async () => {
    setErr(null); setCode(null);
    const r = await be.signinStart();
    if (!r.ok) { setErr(r.error); return; }
    setActive(true);
  };
  const cancel = async () => { await be.signinCancel(); setActive(false); setCode(null); };

  if (!active) {
    return (
      <>
        <Row>
          <Frame hatched>
            <Tag>Library not linked</Tag>
            <div style={{ ...note, marginTop: "8px" }}>
              Link your account once with your phone to see Liked Songs, playlists, albums and artists here.
            </div>
          </Frame>
        </Row>
        <Row><ButtonItem layout="below" bottomSeparator="none" onClick={start}>Link with phone</ButtonItem></Row>
        {err && <Note tone="signal">{err}</Note>}
      </>
    );
  }
  return (
    <>
      <Row>
        <Frame>
          <Tag live>Pairing</Tag>
          {code ? (
            <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: "10px", marginTop: "10px" }}>
              <Qr text={code.url} />
              <div style={{ ...label, textAlign: "center" }}>Scan, or open spotify.com/pair</div>
              <div style={{ ...mono, fontSize: "24px", letterSpacing: "0.18em", color: C.paper }}>{code.code}</div>
              <div style={{ ...note, textAlign: "center" }}>Approve on your phone. This screen finishes by itself.</div>
            </div>
          ) : (
            <div style={{ ...note, marginTop: "8px" }}>{err ?? "Asking Spotify for a pairing code…"}</div>
          )}
        </Frame>
      </Row>
      <Row><ButtonItem layout="below" bottomSeparator="none" onClick={cancel}>Cancel</ButtonItem></Row>
    </>
  );
}

// ---------------------------------------------------------------- now playing

function useClock(running: boolean) {
  const [, tick] = useState(0);
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [running]);
}

function Progress({ pos, dur }: { pos: number; dur: number }) {
  const pct = dur > 0 ? Math.min(100, (pos / dur) * 100) : 0;
  return (
    <div style={{ marginTop: "10px" }}>
      <div style={{ height: "2px", background: C.faint, position: "relative" }}>
        <div style={{ position: "absolute", left: 0, top: 0, bottom: 0, width: `${pct}%`, background: C.paper }} />
      </div>
      <div style={{ ...mono, fontSize: "10px", color: C.paper2, display: "flex", justifyContent: "space-between", marginTop: "4px" }}>
        <span>{clock(pos)}</span><span>{clock(dur)}</span>
      </div>
    </div>
  );
}

const btn: CSSProperties = { minWidth: 0, width: "auto", flex: 1, padding: "8px 0", display: "flex", justifyContent: "center", alignItems: "center" };

function Transport({ s }: { s: Status }) {
  const playing = !s.paused && !s.stopped;
  const on = (v: boolean): CSSProperties => ({ ...btn, color: v ? C.paper : C.paper3 });
  return (
    <Focusable flow-children="horizontal" style={{ display: "flex", gap: "6px", width: "100%" }}>
      <DialogButton style={on(s.shuffle_context)} onClick={() => act("shuffle", !s.shuffle_context)}><FaRandom size={13} /></DialogButton>
      <DialogButton style={btn} onClick={() => act("prev")}><FaStepBackward size={13} /></DialogButton>
      <DialogButton style={{ ...btn, flex: 1.4 }} onClick={() => act("playpause")}>{playing ? <FaPause size={14} /> : <FaPlay size={14} />}</DialogButton>
      <DialogButton style={btn} onClick={() => act("next")}><FaStepForward size={13} /></DialogButton>
      <DialogButton style={on(s.repeat_context || s.repeat_track)}
        onClick={() => act("repeat", s.repeat_track ? "off" : s.repeat_context ? "track" : "context")}>
        <span style={{ position: "relative", display: "inline-flex" }}>
          <FaRedo size={13} />
          {s.repeat_track && <span style={{ ...mono, fontSize: "8px", position: "absolute", right: "-7px", top: "-5px" }}>1</span>}
        </span>
      </DialogButton>
    </Focusable>
  );
}

function Volume({ s }: { s: Status }) {
  const [v, setV] = useState(s.volume);
  const t = useRef<number | undefined>(undefined);
  useEffect(() => { if (t.current === undefined) setV(s.volume); }, [s.volume]);
  const max = s.volume_steps || 100;
  return (
    <SliderField label="Volume" value={v} min={0} max={max} step={1} showValue valueSuffix={max === 100 ? " %" : ""}
      onChange={(n) => {
        setV(n);
        window.clearTimeout(t.current);
        t.current = window.setTimeout(() => { t.current = undefined; act("volume", n); }, 150);
      }} />
  );
}

function NowPlaying({ s }: { s: Status }) {
  const tr = s.track!;
  const playing = !s.paused && !s.stopped;
  const visible = useQuickAccessVisible();
  useClock(playing && visible);
  useEffect(() => { checkLiked(tr.uri); }, [tr.uri]);
  const pos = Math.min(tr.duration, tr.position + (playing ? Date.now() - M.statusAt : 0));
  const liked = M.liked[tr.uri];
  return (
    <>
      <Row>
        <Frame>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "8px" }}>
            <Tag live={playing}>{playing ? "On air" : s.buffering ? "Loading" : "Paused"}</Tag>
            <span style={{ ...label, maxWidth: "55%", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {s.context_name ?? ""}
            </span>
          </div>
          <div style={{ display: "flex", gap: "10px" }}>
            <Art src={tr.album_cover_url} size={76} />
            <div style={{ minWidth: 0, flex: 1 }}>
              <div style={{ fontFamily: SERIF, fontSize: "19px", lineHeight: "22px", color: C.paper, display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical", overflow: "hidden" }}>
                {tr.name}
              </div>
              <div style={{ ...mono, fontSize: "11px", color: C.paper2, marginTop: "4px", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                {tr.artist_names.join(", ")}
              </div>
              <div style={{ ...mono, fontSize: "10px", color: C.paper3, marginTop: "2px", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                {tr.album_name}
              </div>
            </div>
          </div>
          <Progress pos={pos} dur={tr.duration} />
        </Frame>
      </Row>
      <Row><Transport s={s} /></Row>
      {M.summary.account && M.summary.helper && <Row>
        <Field label={liked ? "In Liked Songs" : "Add to Liked Songs"} focusable highlightOnFocus
          onActivate={() => toggleLike(tr.uri)} onClick={() => toggleLike(tr.uri)} bottomSeparator="none">
          {liked ? <FaHeart color={C.signal} /> : <FaRegHeart color={C.paper2} />}
        </Field>
      </Row>}
      <Row><Volume s={s} /></Row>
    </>
  );
}

/** The Connect device that isn't this one and is playing (from the library helper's device list). */
function elsewhere() {
  const d = M.devices;
  if (!d?.now_playing) return null;
  const active = d.devices.find((x) => x.id === d.active_device_id && !x.is_self && x.name !== (M.status?.device_name || M.deviceName));
  return active ? { np: d.now_playing, device: active } : null;
}

function Idle() {
  const away = elsewhere();
  const name = M.status?.device_name || M.deviceName;
  return (
    <>
      <Row>
        <Frame hatched>
          <Tag>Standing by</Tag>
          {away ? (
            <>
              <div style={{ ...label, marginTop: "10px" }}>{away.np.playing && !away.np.paused ? "Playing" : "Paused"} on {away.device.name}</div>
              {away.np.track_name && <div style={{ fontFamily: SERIF, fontSize: "19px", lineHeight: "22px", color: C.paper, marginTop: "4px" }}>{away.np.track_name}</div>}
              {away.np.artist_name && <div style={{ ...mono, fontSize: "11px", color: C.paper2, marginTop: "2px" }}>{away.np.artist_name}</div>}
            </>
          ) : (
            <div style={{ ...note, marginTop: "8px" }}>
              Nothing playing here. Pick <span style={{ color: C.paper }}>{name}</span> in Spotify on your phone or PC, or
              start something below.
            </div>
          )}
        </Frame>
      </Row>
      <Row>
        <ButtonItem layout="below" bottomSeparator="none" onClick={async () => { fail("Couldn't move playback", await be.transfer("here")); }}>
          Play it here
        </ButtonItem>
      </Row>
    </>
  );
}

function Off() {
  return (
    <>
      <Row>
        <Frame hatched>
          <Tag>Receiver off</Tag>
          <div style={{ ...note, marginTop: "8px" }}>Start the receiver to play here.</div>
        </Frame>
      </Row>
      <Row><ButtonItem layout="below" bottomSeparator="none" onClick={async () => { fail("Couldn't start", await be.power(true)); load(); }}>Start</ButtonItem></Row>
    </>
  );
}

function Step({ n, of, title, children }: { n: number; of: number; title: string; children: ReactNode }) {
  return (
    <Row>
      <Frame>
        <div style={{ display: "flex", justifyContent: "space-between" }}>
          <Tag>Setup</Tag><span style={label}>{String(n).padStart(2, "0")} / {String(of).padStart(2, "0")}</span>
        </div>
        <div style={{ fontFamily: SERIF, fontSize: "21px", lineHeight: "25px", color: C.paper, margin: "8px 0 6px" }}>{title}</div>
        {children}
      </Frame>
    </Row>
  );
}

function KeyEntry({ onDone }: { onDone?: () => void }) {
  const [v, setV] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const save = async () => {
    const r = await be.setKey(v);
    if (!r.ok) { setErr(r.error); return; }
    setV(""); setErr(null); onDone?.(); load();
  };
  const fromFile = async () => {
    const r = await be.reloadKey();
    if (!r.ok) setErr(r.error);
    else if (!r.hasKey) setErr(`No valid key in ${KEY_FILE}`);
    else { setErr(null); onDone?.(); load(); }
  };
  return (
    <>
      <Row><TextField label="Soloist API key" bIsPassword value={v} onChange={(e) => setV(e.target.value)} /></Row>
      <Row>
        <Focusable flow-children="horizontal" style={{ display: "flex", gap: "6px" }}>
          <DialogButton style={{ ...btn, flex: 1 }} disabled={v.trim().length < 16} onClick={save}>Save key</DialogButton>
          <DialogButton style={{ ...btn, flex: 1 }} onClick={fromFile}>Load from file</DialogButton>
        </Focusable>
      </Row>
      {err && <Note tone="signal">{err}</Note>}
    </>
  );
}

function Setup() {
  const s = M.summary;
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!(s.running && !s.paired)) { setSlow(false); return; }
    const t = setTimeout(() => setSlow(true), 60000);
    return () => clearTimeout(t);
  }, [s.running, s.paired]);

  if (!s.hasKey) {
    return (
      <>
        <Step n={1} of={3} title="Your Soloist key">
          <div style={note}>
            Spotify's own player (Soloist) needs a free key from your Spotify developer account. Scan to open the
            page, sign in with your Premium account, create the key and copy it.
          </div>
          <div style={{ display: "flex", justifyContent: "center", margin: "12px 0 4px" }}><Qr text={M.keyPage} size={132} /></div>
          <div style={{ ...label, textAlign: "center", letterSpacing: "0.04em", textTransform: "none", overflowWrap: "anywhere" }}>developer.spotify.com/dashboard/soloist</div>
        </Step>
        <KeyEntry />
        <Note>Typing it is slow? Save it as {KEY_FILE} and press Load from file.</Note>
      </>
    );
  }
  if (!s.installed || s.download) {
    const d = s.download;
    const pct = d && d.total ? Math.round((d.done / d.total) * 100) : null;
    return (
      <>
        <Step n={2} of={3} title="Get Spotify's player">
          <div style={note}>
            Downloads Soloist straight from Spotify ({"soloist-builds.spotifycdn.com"}). It updates itself before each
            build expires.
          </div>
          {d && <div style={{ ...mono, fontSize: "11px", color: C.paper, marginTop: "8px" }}>Downloading{pct !== null ? ` ${pct} %` : "…"}</div>}
        </Step>
        {!d && <Row><ButtonItem layout="below" bottomSeparator="none" onClick={async () => { fail("Spotify", await be.installPlayer()); load(); }}>Download from Spotify</ButtonItem></Row>}
      </>
    );
  }
  return (
    <>
      <Step n={3} of={3} title="Pick it in Spotify">
        <div style={note}>
          On your phone, on the same Wi-Fi: open Spotify, tap the devices icon and pick{" "}
          <span style={{ color: C.paper }}>{M.deviceName}</span>. That pairs it for good.
        </div>
        <div style={{ ...label, marginTop: "10px" }}><Tag live>Waiting for Spotify</Tag></div>
      </Step>
      {slow && (
        <Note>
          Not in the list? The phone must be on the same network (not a guest network). If it still doesn't show, the
          firewall may block discovery: run sudo firewall-cmd --permanent --add-service=mdns, then reload it.
        </Note>
      )}
    </>
  );
}

function Header() {
  const m = useModel();
  if (!m.loaded) return <Note>Loading…</Note>;
  const s = m.summary;
  const ready = s.hasKey && s.installed && !s.download;
  return (
    <>
      {!ready ? <Setup /> : !s.running ? <Off /> : !s.paired ? <Setup />
        : m.status?.track && !m.status.stopped && m.status.active ? <NowPlaying s={m.status} /> : <Idle />}
      {s.error && <Note tone="signal">{s.error}</Note>}
    </>
  );
}

// ---------------------------------------------------------------- library

function Entry({ item, shuffle }: { item: Item; shuffle: boolean }) {
  const current = M.status?.context_uri === item.uri;
  const go = () => { if (M.busy !== item.uri) playUri(item.uri, item.name, shuffle); };
  return (
    <Row>
      <Field focusable highlightOnFocus onActivate={go} onClick={go} bottomSeparator="none"
        label={
          <div style={{ display: "flex", alignItems: "center", gap: "10px", minWidth: 0 }}>
            <Art src={item.image} size={34} />
            <div style={{ minWidth: 0 }}>
              <div style={{ fontSize: "13px", color: C.paper, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis", maxWidth: "190px" }}>{item.name}</div>
              <div style={{ ...mono, fontSize: "10px", color: C.paper2, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis", maxWidth: "190px" }}>
                {M.busy === item.uri ? "Starting…" : current ? "Now playing" : item.folder ? `${item.folder} · ${item.sub}` : item.sub}
              </div>
            </div>
          </div>
        } />
    </Row>
  );
}

const SHOW = 40;

function LibList({ kind, extra }: { kind: "playlists" | "albums" | "artists"; extra?: Item[] }) {
  const m = useModel();
  const [n, setN] = useState(SHOW);
  const [shuffle, setShuffle] = useState(() => window.localStorage.getItem("spotify-panel:shuffle") === "1");
  useEffect(() => { openLib(kind); }, [kind]);
  const lib = m.libs[kind];
  const items = Array.isArray(lib) ? [...(extra ?? []), ...lib] : null;
  return (
    <>
      <Row>
        <ToggleField label="Shuffle when starting" checked={shuffle} bottomSeparator="none"
          onChange={(v) => { setShuffle(v); window.localStorage.setItem("spotify-panel:shuffle", v ? "1" : "0"); }} />
      </Row>
      {lib === "loading" || lib === undefined ? <Note>Reading your library…</Note>
        : !items ? <Note tone="signal">{(lib as { error: string }).error}</Note>
          : items.length === 0 ? <Note>Nothing saved here yet.</Note>
            : items.slice(0, n).map((it) => <Entry key={it.uri} item={it} shuffle={shuffle} />)}
      {items && items.length > n && (
        <Row><ButtonItem layout="below" bottomSeparator="none" onClick={() => setN(n + SHOW)}>Show more ({items.length - n})</ButtonItem></Row>
      )}
      {items && <Row><ButtonItem layout="below" bottomSeparator="none" onClick={() => openLib(kind, true)}>Refresh</ButtonItem></Row>}
    </>
  );
}

function Library() {
  const m = useModel();
  const s = m.summary;
  if (!s.paired) return null;
  if (!s.account) return <Section id="playlists" title="Library" defaultOpen summary="Not linked"><SignIn /></Section>;
  const liked: Item = { uri: `spotify:user:${s.account}:collection`, name: "Liked Songs", sub: "Your saved tracks" };
  const count = (k: "playlists" | "albums" | "artists") => { const l = m.libs[k]; return Array.isArray(l) ? `${l.length}` : "Open to load"; };
  return (
    <>
      <Section id="playlists" title="Playlists" defaultOpen summary={count("playlists")}><LibList kind="playlists" extra={[liked]} /></Section>
      <Section id="albums" title="Albums" summary={count("albums")}><LibList kind="albums" /></Section>
      <Section id="artists" title="Artists" summary={count("artists")}><LibList kind="artists" /></Section>
    </>
  );
}

// ---------------------------------------------------------------- devices

function DevicesSection() {
  const m = useModel();
  if (!m.summary.paired || !m.summary.account || !m.devices) return null;
  const here = m.status?.device_name || m.deviceName;
  // is_self is the hidden library helper; this handheld's speaker is the Soloist device with our name.
  const list = m.devices.devices.filter((d) => !d.is_offline && !d.is_self);
  const activeId = m.devices.active_device_id;
  const active = list.find((d) => d.id === activeId);
  return (
    <Section id="devices" title="Devices" summary={active ? `Playing on ${active.name === here ? "this device" : active.name}` : `${list.length} online`}>
      {list.map((d) => {
        const mine = d.name === here;
        const can = (d.can_transfer || mine) && d.id !== activeId;
        const go = () => { if (can) be.transfer(mine ? "here" : d.id).then((r) => fail("Couldn't move playback", r)); };
        return (
          <Row key={d.id}>
            <Field label={<span>{d.name}{mine && <span style={{ ...label, marginLeft: "8px" }}>this</span>}</span>}
              description={<span style={{ ...mono, fontSize: "10px", color: C.paper2 }}>{d.type.toLowerCase()}{d.id === activeId ? " · active" : ""}</span>}
              focusable={can} highlightOnFocus onActivate={go} onClick={go} bottomSeparator="none">
              {can && <span style={label}>{mine ? "Play here" : "Send"}</span>}
            </Field>
          </Row>
        );
      })}
      <Note>Pick a device to move what's playing to it.</Note>
    </Section>
  );
}

// ---------------------------------------------------------------- settings / about

function NameField() {
  const [v, setV] = useState(M.prefs.deviceName);
  const save = async () => {
    const r = await be.setPrefs({ deviceName: v });
    if (fail("Couldn't rename", r) && r.ok) { M.prefs = r.prefs; await load(); }
  };
  return (
    <>
      <Row><TextField label="Speaker name" description={`Empty uses "${M.deviceName}"`} value={v} onChange={(e) => setV(e.target.value)} /></Row>
      {v !== M.prefs.deviceName && <Row><ButtonItem layout="below" bottomSeparator="none" onClick={save}>Save name</ButtonItem></Row>}
    </>
  );
}

function Settings() {
  const m = useModel();
  const [newKey, setNewKey] = useState(false);
  const set = async (patch: Partial<Prefs>) => {
    M.prefs = { ...M.prefs, ...patch }; emit();
    const r = await be.setPrefs(patch);
    if (r.ok) { M.prefs = r.prefs; emit(); } else fail("Couldn't save", r);
  };
  const s = m.summary;
  return (
    <Section id="settings" title="Settings" summary={!s.installed ? "Setup" : s.running ? (s.paired ? "Receiver on" : "Waiting for pairing") : "Receiver off"}>
      <Row>
        <ToggleField label="Receiver" description="Spotify's player on this device. Off frees its memory until you start it again."
          checked={s.running} disabled={!s.hasKey || !s.installed}
          onChange={async (v) => { fail("Spotify", await be.power(v)); load(); }} />
      </Row>
      <Row><ToggleField label="Start with Game Mode" checked={m.prefs.autostart} onChange={(v) => set({ autostart: v })} /></Row>
      <Row><ToggleField label="Track pop-ups" description="Show the new track while Quick Access is closed." checked={m.prefs.toasts} onChange={(v) => set({ toasts: v })} /></Row>
      <Row><ToggleField label="Pause before sleep" checked={m.prefs.pauseOnSleep} onChange={(v) => set({ pauseOnSleep: v })} /></Row>
      <Row><ToggleField label="Colour cover art" description="Off keeps covers in Dossier mono." checked={m.prefs.colourArt} onChange={(v) => set({ colourArt: v })} /></Row>
      <Note>Audio quality (up to lossless) is picked in Spotify's device menu on your phone.</Note>
      <NameField />
      {s.hasKey && (newKey ? <KeyEntry onDone={() => setNewKey(false)} />
        : <Row><ButtonItem layout="below" bottomSeparator="none" onClick={() => setNewKey(true)}>Change Soloist key</ButtonItem></Row>)}
      {s.installed && (
        <Row>
          <ButtonItem layout="below" bottomSeparator="none" disabled={!!s.download}
            onClick={async () => { if (fail("Spotify", await be.installPlayer())) toaster.toast({ title: "Spotify", body: "Player updated" }); load(); }}>
            {s.download ? "Downloading…" : "Re-download player"}
          </ButtonItem>
        </Row>
      )}
      {(s.account || s.pairedBefore) && (
        <Row>
          <ButtonItem layout="below" bottomSeparator="none" onClick={async () => {
            if (!fail("Couldn't sign out", await be.signOut())) return;
            M.status = null; M.devices = null; M.libs = {}; M.liked = {};
            await load();
          }}>Sign out{s.account ? ` of ${s.account}` : ""}</ButtonItem>
        </Row>
      )}
    </Section>
  );
}

function About() {
  return (
    <Section id="about" title="About" summary={`v${VERSION}`}>
      <Note>
        Spotify Panel {VERSION}. Audio comes from Spotify Soloist, Spotify's own headless player, downloaded from
        Spotify with your own key. Your library and device list come from {LIBRESPOT} (GPL-3.0), which runs only while
        this panel is open and never plays audio. Not made or endorsed by Spotify. Needs Premium.
      </Note>
    </Section>
  );
}

let qamVisible = false;

function Panel() {
  const visible = useQuickAccessVisible();
  useEffect(() => {
    qamVisible = visible;
    if (!visible) return;
    load();
    be.touch();
    const t = setInterval(() => be.touch(), 60000);
    return () => clearInterval(t);
  }, [visible]);
  useEffect(() => () => { qamVisible = false; }, []);
  return (
    <div>
      <PanelSection><Header /></PanelSection>
      <Library />
      <DevicesSection />
      <Settings />
      <About />
    </div>
  );
}

// ---------------------------------------------------------------- global

export default definePlugin(() => {
  let lastToast = "";
  const onUpdate = (u: Update) => {
    M.summary = u.state;
    if (u.kind === "status") { M.status = u.data; M.statusAt = Date.now(); }
    else if (u.kind === "devices") M.devices = u.data;
    else if (u.kind === "track" && u.data?.track?.uri && u.data.track.uri !== lastToast) {
      const t = u.data.track;
      const first = lastToast === "";
      lastToast = t.uri;
      if (!first && M.prefs.toasts && !qamVisible) {
        toaster.toast({
          title: t.name || "Spotify",
          body: (t.artist_names ?? []).join(", "),
          logo: t.album_cover_url ? <img src={t.album_cover_url} width={64} height={64}
            style={{ objectFit: "cover", filter: M.prefs.colourArt ? "none" : "grayscale(1)" }} /> : undefined,
          duration: 4000,
        });
      }
    }
    emit();
  };
  const listener = addEventListener<[Update]>("sp_update", onUpdate);

  // Pause before the device sleeps, so music doesn't blast out on wake.
  let unSuspend: (() => void) | undefined;
  try {
    const reg = (window as any).SteamClient?.System?.RegisterForOnSuspendRequest?.(() => {
      if (M.prefs.pauseOnSleep && M.status && !M.status.paused && !M.status.stopped) be.player("pause", null);
    });
    unSuspend = () => reg?.unregister?.();
  } catch { /* older client */ }

  load();

  return {
    name: "Spotify Panel",
    titleView: <div style={{ fontFamily: MONO, fontSize: "13px", letterSpacing: "0.14em", textTransform: "uppercase" }}>Spotify</div>,
    content: <Panel />,
    icon: <FaSpotify />,
    onDismount() {
      removeEventListener("sp_update", listener);
      unSuspend?.();
    },
  };
});
