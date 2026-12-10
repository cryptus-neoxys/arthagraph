const DUCKDB_EXTENSIONS = "https://extensions.duckdb.org";

function origin(value) {
  let url;
  try {
    url = new URL(value);
  } catch {
    throw new Error(`invalid R2 origin: ${JSON.stringify(value)}`);
  }
  if (url.protocol !== "https:" && url.protocol !== "http:") {
    throw new Error(`R2 origin must use http or https: ${JSON.stringify(value)}`);
  }
  if (url.pathname !== "/" || url.search || url.hash) {
    throw new Error(
      `R2 origin must not carry a path, query, or fragment: ${JSON.stringify(value)}`,
    );
  }
  return url.origin;
}

function explorePolicy(r2) {
  return [
    "default-src 'self'",
    "script-src 'self' 'wasm-unsafe-eval'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "font-src 'self'",
    `connect-src 'self' ${r2} ${DUCKDB_EXTENSIONS}`,
    "worker-src 'self' blob:",
    "base-uri 'self'",
    "form-action 'self'",
  ].join("; ");
}

export function renderHeaders({ r2Origin }) {
  const r2 = origin(r2Origin);
  const explore = explorePolicy(r2);
  const worker = [
    "default-src 'self'",
    "script-src 'self' 'wasm-unsafe-eval'",
    `connect-src 'self' ${r2} ${DUCKDB_EXTENSIONS}`,
    "worker-src 'none'",
    "base-uri 'none'",
    "form-action 'none'",
  ].join("; ");
  return `# Generated from config/platform.json by the Astro build. Do not edit.

/*
  X-Content-Type-Options: nosniff
  X-Frame-Options: DENY
  Referrer-Policy: strict-origin-when-cross-origin
  Permissions-Policy: camera=(), microphone=(), geolocation=()
  Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; base-uri 'self'; form-action 'self'
  ! Cache-Control
  Cache-Control: public, max-age=0, stale-while-revalidate=86400

/_astro/*
  ! Cache-Control
  Cache-Control: public, max-age=31536000, immutable

/api/v1/*
  Access-Control-Allow-Origin: *
  ! Cache-Control
  Cache-Control: public, max-age=300, stale-while-revalidate=86400
  Content-Type: application/json; charset=utf-8

/explore
  ! Content-Security-Policy
  Content-Security-Policy: ${explore}
  ! Cache-Control
  Cache-Control: public, max-age=0, stale-while-revalidate=86400

/explore/
  ! Content-Security-Policy
  Content-Security-Policy: ${explore}
  ! Cache-Control
  Cache-Control: public, max-age=0, stale-while-revalidate=86400

/explore/*
  ! Content-Security-Policy
  Content-Security-Policy: ${explore}
  ! Cache-Control
  Cache-Control: public, max-age=0, stale-while-revalidate=86400

/explore/duckdb-browser-mvp.worker.js
  ! Content-Security-Policy
  Content-Security-Policy: ${worker}
  ! Cache-Control
  Cache-Control: public, max-age=0, must-revalidate

/og/*
  ! Cache-Control
  Cache-Control: public, max-age=86400, stale-while-revalidate=604800

/embed/*
  ! Content-Security-Policy
  Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; base-uri 'self'; frame-ancestors *
  ! X-Frame-Options
  X-Robots-Tag: noindex, nofollow
  ! Cache-Control
  Cache-Control: public, max-age=0, stale-while-revalidate=86400
`;
}
