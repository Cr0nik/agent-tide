/**
 * Sanitize raw LLM/CLI output before Markdown rendering, clipboard copy, or TTS.
 * Strips ANSI escapes and OpenAI/Codex Private Use Area citation/widget markers
 * (e.g. `\uE200cite\uE202turn0forecast0\uE201`, `【4:0†source】`) while unwrapping
 * `\uE200entity\uE202[...]\uE201` blocks to their visible display text.
 */

// eslint-disable-next-line no-control-regex
const ANSI_ESCAPE_RE = /\x1b\[[0-9;?]*[ -/]*[@-~]/g;
const OPENAI_PUA_BLOCK_RE = /([ \t]*)\uE200([^\uE201]*)\uE201([ \t]*)/g;
const OPENAI_BRACKET_CITE_RE = /([ \t]*)【\d+(?::\d+)?†[^】]+】([ \t]*)/g;
const OPENAI_PUA_STRAY_RE = /[\uE200-\uE20F]+/g;

export function sanitizeAssistantMessage(text: string): string {
  if (!text) return text;
  let cleaned = text.replace(ANSI_ESCAPE_RE, "");

  const hasMarkers =
    /[\uE200-\uE20F]/.test(cleaned) || /【\d+(?::\d+)?†[^】]+】/.test(cleaned);
  if (!hasMarkers) return cleaned;

  cleaned = cleaned.replace(
    OPENAI_PUA_BLOCK_RE,
    (_match: string, lead: string, body: string, trail: string) => {
      if (body.startsWith("entity\uE202")) {
        const payload = body.slice("entity\uE202".length);
        let display = "";
        if (payload.startsWith("[")) {
          try {
            const parsed: unknown = JSON.parse(payload);
            if (Array.isArray(parsed) && typeof parsed[1] === "string") {
              display = parsed[1];
            }
          } catch {
            display = "";
          }
        }
        if (!display) {
          const parts = payload
            .split("\uE202")
            .map((part) => part.trim())
            .filter(Boolean);
          display = parts.length >= 2 ? parts[1] : parts[0] ?? "";
        }
        return `${lead}${display}${trail}`;
      }
      // Citation / widget metadata (cite, filecite, navlist, weather, image_group, etc.)
      return lead && trail ? " " : "";
    }
  );

  cleaned = cleaned.replace(
    OPENAI_BRACKET_CITE_RE,
    (_match: string, lead: string, trail: string) => (lead && trail ? " " : "")
  );

  cleaned = cleaned.replace(OPENAI_PUA_STRAY_RE, "");
  cleaned = cleaned.replace(/[ \t]+(?=[.,;:!?](?:\s|$))/g, "");
  cleaned = cleaned.replace(/[ \t]+(?=\r?\n|$)/g, "");
  return cleaned;
}

export interface LocalFileRef {
  path: string;
  lines: string;
}

export function parseFileProtocolUrl(raw: string): LocalFileRef | null {
  if (!/^file:\/\//i.test(raw)) return null;
  const hashIdx = raw.indexOf("#");
  const base = hashIdx >= 0 ? raw.slice(0, hashIdx) : raw;
  const hash = hashIdx >= 0 ? raw.slice(hashIdx + 1) : "";
  let path = base.replace(/^file:\/+/i, "");
  try {
    path = decodeURIComponent(path);
  } catch {
    // keep raw path if malformed percent-encoding
  }
  // Restore leading slash for POSIX paths (e.g. /Users/...) while keeping Windows drive letters (C:/...)
  if (path && !/^[A-Za-z]:/.test(path) && !path.startsWith("/")) {
    path = `/${path}`;
  }
  const lineMatch = /^L(\d+)(?:-L?(\d+))?$/i.exec(hash);
  const lines = lineMatch
    ? lineMatch[2]
      ? `L${lineMatch[1]}–${lineMatch[2]}`
      : `L${lineMatch[1]}`
    : "";
  return { path, lines };
}
