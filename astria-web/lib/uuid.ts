// astria-web/lib/uuid.ts
export function uuidv4(): string {
  const c: any = typeof crypto !== "undefined" ? crypto : undefined;

  // 1) randomUUID байвал ашиглана
  if (c?.randomUUID && typeof c.randomUUID === "function") {
    return c.randomUUID();
  }

  // 2) getRandomValues байвал RFC4122 v4 үүсгэнэ
  if (c?.getRandomValues) {
    const bytes = new Uint8Array(16);
    c.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;

    const hex = Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
    return `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`;
  }

  // 3) хамгийн сүүлчийн fallback (унахаас хамгаална)
  return `rid-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}