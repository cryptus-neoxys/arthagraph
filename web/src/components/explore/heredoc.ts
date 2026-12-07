/**
 * Pick a heredoc delimiter that cannot terminate the generated shell command.
 * `?sql=` is untrusted; a fixed delimiter would let a shared query close the
 * heredoc and run the remaining lines as shell commands after a copy/paste.
 */
export function cliHeredocDelimiter(sql: string): string {
  const lines = new Set(sql.split(/\r?\n/).map((line) => line.trim()));
  let delimiter = "ARTHAGRAPH_SQL";
  while (lines.has(delimiter)) delimiter += "_";
  return delimiter;
}
