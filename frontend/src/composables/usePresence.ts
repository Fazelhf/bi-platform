import { usePulse } from "./usePulse";

/** Keeps this user shown as online to others; the beat also carries the badges. */
export function usePresence() {
  usePulse();
}
