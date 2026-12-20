/** Acoustic helpers shared by the recorder and the map. Decibels are logarithmic: never average them arithmetically. */

/** IEC 61672-1 A-weighting gain in dB at frequency f (Hz). */
export function aWeightingDb(f: number): number {
  if (f <= 0) return -Infinity;
  const f2 = f * f;
  const ra =
    (12194 ** 2 * f2 * f2) /
    ((f2 + 20.6 ** 2) * Math.sqrt((f2 + 107.7 ** 2) * (f2 + 737.9 ** 2)) * (f2 + 12194 ** 2));
  return 20 * Math.log10(ra) + 2.0;
}

/** Energetic mean (Leq) of a list of levels. */
export function leq(levels: number[]): number {
  if (levels.length === 0) throw new Error("leq of empty list");
  const e = levels.reduce((s, l) => s + 10 ** (l / 10), 0) / levels.length;
  return 10 * Math.log10(e);
}

/**
 * A-weighted level (dBFS) of one analyser frame.
 * `spectrumDb` is AnalyserNode.getFloatFrequencyData output (dBFS per bin).
 */
export function aWeightedFrameDb(spectrumDb: Float32Array, sampleRate: number, fftSize: number): number {
  let power = 0;
  const binHz = sampleRate / fftSize;
  for (let i = 1; i < spectrumDb.length; i++) {
    const f = i * binHz;
    if (f < 20 || f > 20000) continue;
    power += 10 ** ((spectrumDb[i] + aWeightingDb(f)) / 10);
  }
  return power > 0 ? 10 * Math.log10(power) : -120;
}

/**
 * Phone microphones are uncalibrated. 0 dBFS on most Android/iOS devices lands near 100–110 dB SPL;
 * we assume 100 and let the contributor add their own offset (meter − phone, e.g. from a reference
 * meter). The result is the corrected level: what the app shows and submits as laeq_db. The offset
 * is submitted alongside only as metadata and must not be added again.
 */
export const DEFAULT_FULL_SCALE_SPL = 100;

export function toSpl(dbfs: number, calibrationOffset: number): number {
  return dbfs + DEFAULT_FULL_SCALE_SPL + calibrationOffset;
}

/** Plain-language comparison for a level, used next to numbers. */
/** Everyday comparison for a level; the text lives in the locales as `record.like_<key>`. */
export type LevelKey = "library" | "quietStreet" | "conversation" | "busyRoad" | "heavyTraffic" | "horns";
export function levelKey(db: number): LevelKey {
  if (db < 40) return "library";
  if (db < 50) return "quietStreet";
  if (db < 60) return "conversation";
  if (db < 70) return "busyRoad";
  if (db < 80) return "heavyTraffic";
  return "horns";
}
