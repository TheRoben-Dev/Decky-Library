import { callable } from "@decky/api";

export interface Track {
  uri: string; name: string; artist_names: string[]; album_name: string; album_cover_url?: string | null;
  position: number; duration: number;
}

export interface Status {
  username: string; device_id: string; device_name: string; context_uri: string | null; context_name: string | null;
  stopped: boolean; paused: boolean; buffering: boolean; volume: number; volume_steps: number;
  repeat_context: boolean; repeat_track: boolean; shuffle_context: boolean; track: Track | null;
}

export interface Device {
  id: string; name: string; type: string; volume: number; is_self: boolean; is_active: boolean;
  is_offline: boolean; can_transfer: boolean;
}

export interface NowPlaying {
  context_uri: string; track_uri: string; track_name: string; artist_name: string; album_name: string;
  paused: boolean; playing: boolean; position: number; duration: number;
}

export interface Devices { active_device_id: string; devices: Device[]; now_playing?: NowPlaying | null }

export interface Prefs {
  autostart: boolean; deviceName: string; bitrate: 96 | 160 | 320; normalise: boolean; toasts: boolean;
  pauseOnSleep: boolean; colourArt: boolean;
}

export interface Summary { account: string | null; running: boolean; signingIn: boolean; error: string | null }

export interface Item { uri: string; name: string; sub: string; image?: string | null; folder?: string }

export interface PairCode { url: string; code: string; expires_at: string }

type Fail = { ok: false; error: string };
type Ok<T> = ({ ok: true } & T) | Fail;

export type Update = { kind: "status" | "devices" | "track" | "error" | "daemon"; data: any; state: Summary };

export const getState = callable<[], Ok<Summary & { prefs: Prefs; status: Status | null; devices: Devices | null; deviceName: string }>>("get_state");
export const setPrefs = callable<[patch: Partial<Prefs>], Ok<{ prefs: Prefs }>>("set_prefs");
export const power = callable<[on: boolean], Ok<Summary>>("power");
export const signinStart = callable<[], Ok<{}>>("signin_start");
export const signinPoll = callable<[], Ok<{ account: string | null; code: PairCode | null; running: boolean; error: string | null }>>("signin_poll");
export const signinCancel = callable<[], Ok<{}>>("signin_cancel");
export const signOut = callable<[], Ok<{}>>("sign_out");
export type Action = "playpause" | "pause" | "resume" | "next" | "prev" | "volume" | "seek" | "shuffle" | "repeat" | "repeat_track";
export const player = callable<[action: Action, value?: number | boolean | null], Ok<{}>>("player");
export const play = callable<[uri: string, shuffle: boolean], Ok<{}>>("play");
export const library = callable<[kind: "playlists" | "albums" | "artists"], Ok<{ items: Item[]; total: number }>>("library");
export const liked = callable<[uri: string], Ok<{ liked: boolean }>>("liked");
export const setLiked = callable<[uri: string, liked: boolean], Ok<{}>>("set_liked");
export const transfer = callable<[deviceId: string], Ok<{}>>("transfer");
