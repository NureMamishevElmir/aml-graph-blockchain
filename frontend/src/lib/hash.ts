/** SHA-256 у браузері через Web Crypto. Повертає 0x-рядок (64 hex), як очікує контракт (bytes32). */
export async function sha256Bytes(data: ArrayBuffer | Uint8Array): Promise<string> {
  const buf = data instanceof Uint8Array ? (data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength) as ArrayBuffer) : data;
  const digest = await crypto.subtle.digest("SHA-256", buf);
  return "0x" + Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

export async function sha256Text(text: string): Promise<string> {
  return sha256Bytes(new TextEncoder().encode(text));
}

export async function sha256File(file: Blob): Promise<string> {
  return sha256Bytes(await file.arrayBuffer());
}

/** Порівняння хешів без урахування регістру та префікса 0x. */
export function sameHash(a: string, b: string): boolean {
  const n = (x: string) => x.toLowerCase().replace(/^0x/, "");
  return n(a) === n(b);
}
