// The beat's own rules, as the desktop's (no page code here): bar lines, the count in, snapping a loop to beats,
// half and double tempo, and beat 1 from the player's taps.

export const METERS = [   // as the desktop's Beat window: label, beats in a bar, compound (each beat three eighths)
  ["2/4", 2, false], ["3/4", 3, false], ["4/4", 4, false], ["5/4", 5, false], ["6/4", 6, false], ["7/4", 7, false],
  ["9/4", 9, false], ["12/4", 12, false], ["6/8", 2, true], ["9/8", 3, true], ["12/8", 4, true],
];

const nearestIndex = (beats, t) => {
  let lo = 0, hi = beats.length;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (beats[mid] < t) lo = mid + 1; else hi = mid; }
  if (lo >= beats.length) return beats.length - 1;
  if (lo > 0 && t - beats[lo - 1] < beats[lo] - t) return lo - 1;
  return lo;
};
export { nearestIndex };

// Which beats are beat 1: counted from the first beat 1, starting again at each restart the finder heard and at
// each beat 1 the player set (a player's beat 1 holds until the next), counting back from the first player's one.
export function barIndexes(beats, perBar, downbeat, restarts = [], marks = []) {
  const n = beats.length;
  if (!n || perBar < 1) return [];
  const starts = new Map();   // beat index -> a count starts here
  const markIdx = marks.map((t) => nearestIndex(beats, t)).sort((a, b) => a - b);
  for (const t of restarts) starts.set(nearestIndex(beats, t), true);
  let first = downbeat;
  if (markIdx.length) {
    // before the first player's beat 1, count back from it in whole bars
    first = markIdx[0] % perBar;
    for (const [k] of starts) if (k < markIdx[0]) starts.delete(k);
    for (const k of markIdx) starts.set(k, true);
  }
  const ones = [];
  let next = first;
  for (let i = 0; i < n; i++) {
    if (starts.has(i) && i >= first) next = i;
    if (i === next) { ones.push(i); next = i + perBar; }
  }
  return ones;
}

// The count in before playing from `position` (main_window.count_in_plan): ([[seconds, accented]], lead), or null.
export function countInPlan(beats, ones, perBarDefault, position, bars, speed) {
  if (!beats || beats.length < 4 || (bars !== 1 && bars !== 2)) return null;
  let i = 0;
  while (i < beats.length && beats[i] < position - 0.03) i++;
  if (i >= beats.length) return null;
  const near = [];
  for (let k = Math.max(0, i - 4); k < Math.min(beats.length, i + 5) - 1; k++) near.push(beats[k + 1] - beats[k]);
  near.sort((a, b) => a - b);
  const beat = near.length ? (near.length % 2 ? near[near.length >> 1] : (near[near.length / 2 - 1] + near[near.length / 2]) / 2) : 0;
  if (beat <= 0.05) return null;
  const before = ones.filter((b) => b <= i);
  let perBar = perBarDefault || 4;
  if (before.length >= 2) perBar = before[before.length - 1] - before[before.length - 2] || perBar;
  else if (before.length && ones.length > before.length) perBar = ones[before.length] - before[before.length - 1] || perBar;
  const into = before.length ? (((i - before[before.length - 1]) % perBar) + perBar) % perBar : 0;
  const count = (bars - 1) * perBar + (into || perBar);
  const gap = beat / speed;
  const lead = count * gap - Math.max(0, beats[i] - position) / speed;
  const clicks = [];
  for (let m = count; m > 0; m--) {
    const at = (count - m) * gap;
    if (at >= lead - 0.01) break;
    const place = (((into - m) % perBar) + perBar) % perBar;
    const j = count - m;
    if (bars === 2 && j < perBar && (perBar % 2 === 0 ? j % 2 : j)) continue;
    clicks.push([at, place === 0]);
  }
  return { clicks, lead: Math.max(0, lead) };
}

// A dragged stretch on whole beats (waveform_widget.snap_range): nearest beat to each end, at least one beat long.
export function snapRange(beats, start, end) {
  if (!beats || beats.length < 2) return [start, end];
  const i = nearestIndex(beats, start);
  let j = nearestIndex(beats, end);
  if (j <= i) j = Math.min(beats.length - 1, i + 1);
  return [beats[i], beats[j]];
}

// The Beat window's half and double (tempo_scale.scale_result).
export function scaleResult(result, scale, keep = []) {
  let beats = [...(result.beats || [])];
  const steps = scale > 0 ? Math.round(Math.log2(scale)) : 0;
  if (!steps || beats.length < 4) return result;
  let downbeat = result.downbeat || 0;
  keep = [...keep, ...(result.restarts || [])];
  for (let s = 0; s < Math.abs(steps); s++) {
    if (beats.length < 4) break;
    if (steps > 0) {
      const out = [];
      for (let k = 0; k + 1 < beats.length; k++) out.push(beats[k], (beats[k] + beats[k + 1]) / 2);
      out.push(beats[beats.length - 1]);
      beats = out; downbeat *= 2;
    } else {
      const votes = [0, 0];
      for (const t of keep) votes[nearestIndex(beats, t) % 2] += 1;
      votes[downbeat % 2] += 0.5;
      const parity = votes[0] >= votes[1] ? 0 : 1;
      beats = beats.filter((_, k) => k % 2 === parity);
      downbeat = downbeat >= parity ? Math.floor((downbeat - parity) / 2) : 0;
    }
  }
  return { ...result, beats, downbeat, bpm: (result.bpm || 0) * 2 ** steps };
}

// Beat 1 from the player's taps on it: the bar position most taps agree on (the latest on a tie).
export function downbeatFromTaps(beats, perBar, taps) {
  if (!beats.length || !taps.length) return null;
  const votes = new Map();
  let latest = null;
  for (const t of taps) {
    const k = nearestIndex(beats, t), place = k % perBar;
    votes.set(place, (votes.get(place) || 0) + 1);
    latest = k;
  }
  let best = null;
  for (const [place, v] of votes) if (best === null || v > votes.get(best) || (v === votes.get(best) && place === latest % perBar)) best = place;
  return best;   // beats whose index % perBar == best are beat 1
}

// Beats spaced evenly from the player's tapped tempo over the whole track (when the finder heard nothing to follow).
export function evenBeats(taps, duration) {
  if (taps.length < 2) return [];
  const gaps = taps.slice(1).map((t, i) => t - taps[i]).sort((a, b) => a - b);
  const period = gaps[gaps.length >> 1];
  if (!(period > 0.1)) return [];
  const out = [];
  let t = taps[0];
  while (t - period >= 0) t -= period;
  for (; t <= duration; t += period) out.push(t);
  return out;
}
