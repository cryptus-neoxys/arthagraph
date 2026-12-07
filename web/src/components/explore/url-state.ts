const SQL_PARAM = "sql";
const GZIP_MAGIC_0 = 0x1f;
const GZIP_MAGIC_1 = 0x8b;
const BASE64_CHUNK = 0x8000;

function bytesToBase64Url(bytes: Uint8Array): string {
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += BASE64_CHUNK) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + BASE64_CHUNK));
  }
  return btoa(binary).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
}

function base64UrlToBytes(value: string): Uint8Array<ArrayBuffer> {
  const base64 = value.replaceAll("-", "+").replaceAll("_", "/");
  const padded = base64.padEnd(Math.ceil(base64.length / 4) * 4, "=");
  const binary = atob(padded);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return bytes;
}

/**
 * URL state is gzip-compressed before base64url encoding. Browsers without
 * CompressionStream fall back to plain base64url UTF-8; the gzip magic bytes
 * let the reader tell the two apart without a format prefix.
 */
export async function encodeSql(sql: string): Promise<string> {
  const bytes = new TextEncoder().encode(sql);
  if (bytes.length > 0 && typeof CompressionStream === "function") {
    try {
      const compressed = new Uint8Array(
        await new Response(
          new Blob([bytes]).stream().pipeThrough(new CompressionStream("gzip")),
        ).arrayBuffer(),
      );
      return bytesToBase64Url(compressed);
    } catch {
      // Fall through to plain base64url when compression is unavailable.
    }
  }
  return bytesToBase64Url(bytes);
}

export async function decodeSql(token: string): Promise<string | null> {
  try {
    const bytes = base64UrlToBytes(token);
    if (
      bytes.length >= 2 &&
      bytes[0] === GZIP_MAGIC_0 &&
      bytes[1] === GZIP_MAGIC_1 &&
      typeof DecompressionStream === "function"
    ) {
      try {
        const payload = new Uint8Array(bytes);
        return await new Response(
          new Blob([payload]).stream().pipeThrough(new DecompressionStream("gzip")),
        ).text();
      } catch {
        // Not a gzip payload after all; decode it as plain UTF-8 below.
      }
    }
    return new TextDecoder().decode(bytes);
  } catch {
    return null;
  }
}

export async function readSqlFromLocation(): Promise<string | null> {
  const token = new URL(window.location.href).searchParams.get(SQL_PARAM);
  if (!token) return null;
  return decodeSql(token);
}

export async function buildShareUrl(sql: string): Promise<string> {
  const url = new URL(window.location.href);
  if (sql.trim().length > 0) {
    url.searchParams.set(SQL_PARAM, await encodeSql(sql));
  } else {
    url.searchParams.delete(SQL_PARAM);
  }
  return url.toString();
}

export async function syncSqlUrl(sql: string): Promise<void> {
  const url = await buildShareUrl(sql);
  window.history.replaceState(window.history.state, "", url);
}
