// Đồng bộ chính xác logic từ Demo98-Sync.zip (src/core.ts)
export type Cue = {
  id: number;
  start: number;
  end: number;
  text: string;
  vi: string;
};

export function stamp(n: number): string {
  const pad = (v: number, k = 2) => String(Math.floor(Math.max(0, v))).padStart(k, "0");
  return `${pad(n / 3600000)}:${pad((n / 60000) % 60)}:${pad((n / 1000) % 60)},${pad(n % 1000, 3)}`;
}

function ms(t: string): number {
  if (!/^\d{2,}:[0-5]\d:[0-5]\d[,.]\d{3}$/.test(t)) throw Error("Sai mã thời gian");
  const [h, m, s, f] = t.split(/[:,.]/).map(Number);
  const n = ((h * 60 + m) * 60 + s) * 1000 + f;
  if (!Number.isSafeInteger(n)) throw Error("Thời gian ngoài phạm vi");
  return n;
}

export function parse(raw: string): Cue[] {
  const ids = new Set<number>();
  return raw
    .replace(/^\uFEFF/, "")
    .replace(/\r\n?/g, "\n")
    .trim()
    .split(/\n[ \t]*\n+/)
    .map((block, i) => {
      const [key, range, ...lines] = block.split("\n");
      const id = Number(key);
      const text = lines.join("\n").trim();
      const pair = range?.trim().split(/\s*-->\s*/);
      if (!/^\d+$/.test(key.trim()) || !Number.isSafeInteger(id) || ids.has(id) || !text || pair?.length !== 2) {
        throw Error("Kiểm tra khối SRT " + (i + 1));
      }
      const [start, end] = pair.map(ms);
      if (end <= start) throw Error("Sai thời lượng câu " + id);
      ids.add(id);
      return { id, start, end, text, vi: "" };
    });
}

export function serialize(rows: Cue[]): string {
  if (!rows.length || rows.some((r) => !r.vi.trim() || /\n\s*\n/.test(r.vi.trim()))) {
    throw Error("Còn câu rỗng hoặc có dòng trống");
  }
  return rows.map((r) => [r.id, `${stamp(r.start)} --> ${stamp(r.end)}`, r.vi.trim()].join("\r\n")).join("\r\n\r\n") + "\r\n";
}

export function geometry(c: Pick<Cue, "start" | "end">, scale: number): { left: number; width: number } {
  return { left: (c.start * scale) / 1000, width: ((c.end - c.start) * scale) / 1000 };
}

export function apply(
  rows: Cue[],
  job: string,
  reply: { jobId: string; items: { id: number; vi: string }[] }
): Cue[] {
  if (reply.jobId !== job) throw Error("Sai tác vụ");
  const missing = rows.filter((r) => !r.vi.trim());
  const map = new Map(reply.items.map((x) => [x.id, x.vi]));
  if (
    map.size !== missing.length ||
    map.size !== reply.items.length ||
    missing.some((r) => typeof map.get(r.id) !== "string" || !map.get(r.id)?.trim())
  ) {
    throw Error("Sai danh sách câu dịch");
  }
  return rows.map((r) => (r.vi.trim() ? r : { ...r, vi: map.get(r.id)! }));
}

export function bounds(c: Pick<Cue, "start" | "end">, d: number): "" | "Ngoài video" | "Vượt cuối video" {
  if (!d || c.end <= d) return "";
  return c.start >= d ? "Ngoài video" : "Vượt cuối video";
}

export function retime(c: Cue, a: string, b: string, d: number): Cue {
  const start = ms(a.trim());
  const end = ms(b.trim());
  if (start >= end || (d > 0 && end > d)) throw Error("Cần 0 ≤ bắt đầu < kết thúc ≤ thời lượng video");
  return { ...c, start, end };
}

export function shift(rows: Cue[], delta: number, d: number): Cue[] {
  const next = rows.map((c) => ({ ...c, start: c.start + delta, end: c.end + delta }));
  if (!rows.length || !Number.isSafeInteger(delta) || next.some((c) => c.start < 0 || !Number.isSafeInteger(c.end) || (d && c.end > d))) {
    throw Error("Dịch mốc này sẽ làm mất câu ở đầu hoặc cuối video.");
  }
  return next;
}

export function targetMs(x: number, zoom: number, d: number): number {
  return Math.max(0, Math.min(d, Math.round((x * 1000) / zoom)));
}

export function voiceRange(
  start: number,
  duration: number,
  limit: number
): { start: number; end: number; before: number; after: number } {
  return {
    start: Math.max(0, start),
    end: Math.max(0, start + duration),
    before: Math.max(0, -start),
    after: limit ? Math.max(0, start + duration - limit) : 0,
  };
}

export function audioPosition(clock: number, offset: number, duration: number): number | null {
  const t = clock - offset;
  return t >= 0 && t < duration ? t : null;
}
