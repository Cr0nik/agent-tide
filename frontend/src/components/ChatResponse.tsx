import { Check, Download, Expand, ExternalLink, FileCode2, FileText, Image as ImageIcon, X } from "lucide-react";
import { isValidElement, memo, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { parseFileProtocolUrl, sanitizeAssistantMessage } from "../formatMessage";
import { downloadChatFile, ImageLightbox, type PreviewImage } from "./ImageLightbox";
import type { ChatMessage } from "../types";

interface Artifact { name: string; url: string; mime_type: string }

function isArtifactUrl(value: unknown, threadId: string): boolean {
  if (typeof value !== "string") return false;
  const prefix = `/api/chats/${threadId}/artifacts/`;
  return value.startsWith(prefix) && /^[\w-]+\/[^/?#\\]+$/.test(value.slice(prefix.length)) &&
    !/\/(?:\.|%2e){1,2}$/i.test(value);
}

function artifactsOf(message: ChatMessage): Artifact[] {
  const value = message.metadata.artifacts;
  return Array.isArray(value) ? value.filter((item): item is Artifact =>
    item && typeof item.name === "string" && typeof item.mime_type === "string" &&
    isArtifactUrl(item.url, message.thread_id)
  ) : [];
}

function externalUrl(value: string): string | undefined {
  if (!/^https?:\/\//i.test(value)) return;
  try { return new URL(value).href; } catch { return; }
}

export function requestedTab(message?: ChatMessage): string | undefined {
  const value = message?.metadata.open_tab;
  if (!message || typeof value !== "string") return;
  return externalUrl(value) ?? (isArtifactUrl(value, message.thread_id) ? value : undefined);
}

let nextDiagram = 0;
const Diagram = memo(function Diagram({ source }: { source: string }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [image, setImage] = useState("");
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let cancelled = false;
    setImage("");
    setFailed(false);
    void (async () => {
      const { default: mermaid } = await import("mermaid");
      if (cancelled) return;
      mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: "dark",
        flowchart: { htmlLabels: false }, suppressErrorRendering: true });
      const { svg } = await mermaid.render(`tide-diagram-${++nextDiagram}`, source);
      if (cancelled) return;
      const root = new DOMParser().parseFromString(svg, "image/svg+xml").documentElement as unknown as SVGSVGElement;
      const { width, height } = root.viewBox.baseVal;
      if (width > 0 && height > 0) {
        root.setAttribute("width", String(width));
        root.setAttribute("height", String(height));
      }
      setImage("data:image/svg+xml;charset=utf-8," + encodeURIComponent(new XMLSerializer().serializeToString(root)));
    })().catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, [source]);
  if (failed) {
    return (
      <details className="chat-diagram-fallback">
        <summary>Diagrama inválido · ver código</summary>
        <pre>{source}</pre>
      </details>
    );
  }
  return image ? <figure className="chat-diagram">
    <figcaption>
      <span>Diagrama</span>
      <button type="button" onClick={() => dialog.current?.showModal()}>
        <Expand size={13} /> Ampliar
      </button>
    </figcaption>
    <img src={image} alt="Diagrama da resposta" />
    <dialog ref={dialog} aria-label="Diagrama ampliado">
      <header>
        <span>Diagrama</span>
        <button type="button" onClick={() => dialog.current?.close()}>
          <X size={14} /> Fechar
        </button>
      </header>
      <div className="diagram-scroll" tabIndex={0}><img src={image} alt="Diagrama em tamanho original" /></div>
    </dialog>
  </figure> : <span className="text-xs text-slate-400">Desenhando diagrama…</span>;
});

const TIDE_FILE_HASH_PREFIX = "#tide-file:";

type MdastNode = { type: string; value?: string; children?: MdastNode[] };

function remarkSoftBreaks() {
  return (tree: MdastNode) => {
    const visit = (node: MdastNode, inBreakable: boolean) => {
      if (!Array.isArray(node.children)) return;
      if (node.type === "code" || node.type === "inlineCode" || node.type === "table") return;
      const nextBreakable = inBreakable || node.type === "paragraph";
      const nextChildren: MdastNode[] = [];
      for (const child of node.children) {
        if (
          nextBreakable &&
          child.type === "text" &&
          typeof child.value === "string" &&
          child.value.includes("\n")
        ) {
          const lines = child.value.split(/\r?\n/);
          lines.forEach((line, idx) => {
            if (line) nextChildren.push({ type: "text", value: line });
            if (idx < lines.length - 1) nextChildren.push({ type: "break" });
          });
        } else {
          visit(child, nextBreakable);
          nextChildren.push(child);
        }
      }
      node.children = nextChildren;
    };
    visit(tree, false);
  };
}

const FileRefChip = memo(function FileRefChip({
  path,
  lines,
  children,
}: {
  path: string;
  lines: string;
  children: ReactNode;
}) {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<number | null>(null);
  useEffect(() => {
    return () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    };
  }, []);
  const fullTarget = lines ? `${path}#${lines.replace("–", "-")}` : path;
  return (
    <button
      type="button"
      onClick={() => {
        if (timerRef.current !== null) window.clearTimeout(timerRef.current);
        void navigator.clipboard?.writeText(fullTarget).then(() => {
          setCopied(true);
          timerRef.current = window.setTimeout(() => setCopied(false), 1600);
        });
      }}
      title={copied ? "Caminho copiado" : `${fullTarget} · Clique para copiar caminho`}
      className="chat-file-ref"
    >
      {copied ? <Check className="h-3 w-3 shrink-0 text-tide-ready" /> : <FileCode2 className="h-3 w-3 shrink-0 text-tide-light/85" />}
      <span>{children}</span>
      {lines && <span className="chat-file-ref-lines">{lines}</span>}
    </button>
  );
});

function extractNodeText(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(extractNodeText).join("");
  if (isValidElement<{ children?: ReactNode }>(node)) return extractNodeText(node.props.children);
  return "";
}

function guessImageName(src: string, alt?: string): string {
  try {
    const clean = decodeURIComponent(src.split("?")[0].split("#")[0].split("/").pop() ?? "");
    if (clean && /\.[a-z0-9]{2,5}$/i.test(clean)) return clean;
  } catch {
    // ignore malformed URI
  }
  const base = (alt || "imagem").trim().replace(/[^\w.-]+/g, "_").slice(0, 60) || "imagem";
  return /\.[a-z0-9]{2,5}$/i.test(base) ? base : `${base}.png`;
}

const plugins = [remarkGfm, remarkSoftBreaks];

export const ChatResponse = memo(function ChatResponse({ message }: { message: ChatMessage }) {
  const artifacts = useMemo(() => artifactsOf(message), [message]);
  const tab = requestedTab(message);
  const cleanContent = useMemo(() => sanitizeAssistantMessage(message.content), [message.content]);
  const [previewImage, setPreviewImage] = useState<PreviewImage | null>(null);
  const thumbImgRefs = useRef<Record<string, HTMLImageElement | null>>({});

  const artifactByUrl = useMemo(() => {
    const map = new Map<string, Artifact>();
    for (const a of artifacts) map.set(a.url, a);
    return map;
  }, [artifacts]);

  const components = useMemo<Components>(
    () => ({
      table: ({ children }) => (
        <div className="chat-markdown-table" role="region" aria-label="Tabela da resposta" tabIndex={0}>
          <table>{children}</table>
        </div>
      ),
      pre: ({ node, children }) => {
        const code = node?.children[0];
        if (
          code?.type === "element" &&
          code.tagName === "code" &&
          Array.isArray(code.properties.className) &&
          code.properties.className.includes("language-mermaid")
        ) {
          return <Diagram source={code.children.map((part) => (part.type === "text" ? part.value : "")).join("")} />;
        }
        return <pre>{children}</pre>;
      },
      a: ({ href, children }) => {
        if (href && href.startsWith(TIDE_FILE_HASH_PREFIX)) {
          let decoded = "";
          try {
            decoded = decodeURIComponent(href.slice(TIDE_FILE_HASH_PREFIX.length));
          } catch {
            decoded = "";
          }
          const fileRef = parseFileProtocolUrl(decoded);
          if (fileRef) {
            return (
              <FileRefChip path={fileRef.path} lines={fileRef.lines}>
                {children}
              </FileRefChip>
            );
          }
        }
        const matchedArtifact = href ? artifactByUrl.get(href) : undefined;
        if (matchedArtifact) {
          const label = extractNodeText(children);
          const wantsDownload = /baixar|download|salvar/i.test(label);
          if (matchedArtifact.mime_type.startsWith("image/") && !wantsDownload) {
            return (
              <button
                type="button"
                onClick={() => setPreviewImage({ src: matchedArtifact.url, name: matchedArtifact.name })}
                className="chat-inline-artifact-btn"
                title={`Visualizar ${matchedArtifact.name}`}
              >
                <ImageIcon className="h-3.5 w-3.5 shrink-0" />
                <span>{children}</span>
              </button>
            );
          }
          return (
            <button
              type="button"
              onClick={() =>
                void downloadChatFile(
                  matchedArtifact.url,
                  matchedArtifact.name,
                  thumbImgRefs.current[matchedArtifact.url]
                )
              }
              className="chat-inline-artifact-btn"
              title={`Baixar ${matchedArtifact.name}`}
            >
              <Download className="h-3.5 w-3.5 shrink-0" />
              <span>{children}</span>
            </button>
          );
        }
        return href ? (
          <a href={href} target="_blank" rel="noopener noreferrer">
            {children}
          </a>
        ) : (
          <span title="Arquivo indisponível nesta resposta">{children} (link indisponível)</span>
        );
      },
      img: ({ src, alt }) => {
        if (!src) return <span>{alt || "Imagem"} (arquivo indisponível)</span>;
        const matched = artifactByUrl.get(src);
        const name = matched?.name || guessImageName(src, alt);
        return (
          <span className="chat-inline-image-wrap group relative inline-flex flex-col overflow-hidden rounded-xl border border-tide-light/18 bg-abyss/80">
            <button
              type="button"
              onClick={() => setPreviewImage({ src, name, alt: alt || name })}
              className="relative block cursor-zoom-in text-left focus-visible:outline-none"
              title={`Ampliar ${name}`}
            >
              <img
                src={src}
                alt={alt || "Imagem da resposta"}
                loading="lazy"
                referrerPolicy="no-referrer"
                className="max-h-96 max-w-full object-contain transition-opacity group-hover:opacity-95"
              />
              <span className="pointer-events-none absolute right-2 top-2 inline-flex items-center gap-1 rounded-lg border border-tide-light/25 bg-abyss/85 px-2 py-1 text-[10.5px] font-medium text-tide-glacial opacity-0 backdrop-blur-sm transition-opacity group-hover:opacity-100">
                <Expand className="h-3 w-3" />
                Ampliar
              </span>
            </button>
          </span>
        );
      },
    }),
    [artifactByUrl]
  );

  function resolveUrl(raw: string): string {
    const external = externalUrl(raw);
    if (external) return external;
    if (parseFileProtocolUrl(raw)) return `${TIDE_FILE_HASH_PREFIX}${encodeURIComponent(raw)}`;
    if (isArtifactUrl(raw, message.thread_id)) return raw;
    const attachmentPrefix = `/api/chats/${message.thread_id}/attachments/`;
    if (raw.startsWith(attachmentPrefix) && /^[\w-]+$/.test(raw.slice(attachmentPrefix.length))) return raw;
    let name: string;
    try {
      name = decodeURIComponent(raw.replaceAll("\\", "/").split("/").pop() ?? "");
    } catch {
      return "";
    }
    return artifacts.find((a) => a.name === name)?.url ?? "";
  }

  return (
    <div className="chat-markdown">
      <Markdown remarkPlugins={plugins} components={components} urlTransform={resolveUrl} skipHtml>
        {cleanContent}
      </Markdown>
      {(artifacts.length > 0 || tab) && (
        <div className="mt-3 flex flex-wrap items-start gap-2">
          {artifacts.map((a) => {
            const isImage = a.mime_type.startsWith("image/");
            const showThumb = isImage && !message.content.includes("![");
            if (isImage) {
              return (
                <div
                  key={a.url}
                  className="group inline-flex max-w-full flex-col overflow-hidden rounded-xl border border-tide-light/18 bg-abyss/80 transition-colors hover:border-tide-light/35"
                >
                  {showThumb && (
                    <button
                      type="button"
                      onClick={() => setPreviewImage({ src: a.url, name: a.name })}
                      className="relative block cursor-zoom-in overflow-hidden bg-abyss/90 text-left focus-visible:outline-none"
                      title={`Visualizar ${a.name} em tela cheia`}
                    >
                      <img
                        ref={(el) => {
                          thumbImgRefs.current[a.url] = el;
                        }}
                        src={a.url}
                        className="max-h-72 max-w-full object-contain transition-opacity group-hover:opacity-95"
                        loading="lazy"
                        alt={a.name}
                      />
                      <span className="pointer-events-none absolute right-2 top-2 inline-flex items-center gap-1 rounded-lg border border-tide-light/25 bg-abyss/85 px-2 py-1 text-[10.5px] font-medium text-tide-glacial opacity-0 backdrop-blur-sm transition-opacity group-hover:opacity-100">
                        <Expand className="h-3 w-3" />
                        Ampliar
                      </span>
                    </button>
                  )}
                  <div className="flex items-center justify-between gap-3 border-t border-tide-light/12 bg-surface/65 px-2.5 py-1.5">
                    <span className="inline-flex min-w-0 items-center gap-1.5 text-[11px] font-medium text-tide-glacial">
                      <ImageIcon className="h-3.5 w-3.5 shrink-0 text-tide-light" />
                      <span className="max-w-[200px] truncate">{a.name}</span>
                    </span>
                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        onClick={() => setPreviewImage({ src: a.url, name: a.name })}
                        className="inline-flex items-center gap-1 rounded-lg border border-tide-light/15 bg-abyss/75 px-2 py-0.5 text-[10.5px] font-medium text-slate-200 transition-colors hover:border-tide-light/35 hover:bg-elevated hover:text-tide-glacial"
                        title={`Visualizar ${a.name}`}
                      >
                        <Expand className="h-3 w-3" />
                        <span>Visualizar</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => void downloadChatFile(a.url, a.name, thumbImgRefs.current[a.url])}
                        className="inline-flex items-center gap-1 rounded-lg border border-tide-action/35 bg-tide-action/15 px-2 py-0.5 text-[10.5px] font-medium text-tide-glacial transition-colors hover:border-tide-action/55 hover:bg-tide-action/25"
                        title={`Baixar ${a.name}`}
                      >
                        <Download className="h-3 w-3" />
                        <span>Baixar</span>
                      </button>
                    </div>
                  </div>
                </div>
              );
            }
            return (
              <div
                key={a.url}
                className="inline-flex items-center overflow-hidden rounded-xl border border-tide-light/18 bg-abyss/75 text-xs font-medium text-tide-glacial transition-colors hover:border-tide-light/35"
              >
                <a
                  href={a.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="chat-action-link inline-flex items-center gap-2 px-3 py-1.5 hover:bg-elevated/80 transition-colors"
                >
                  <FileText className="h-3.5 w-3.5 shrink-0 text-tide-light" />
                  <span className="max-w-[240px] truncate">{a.name}</span>
                  <ExternalLink className="h-3 w-3 shrink-0 text-slate-400" />
                </a>
                <button
                  type="button"
                  onClick={() => void downloadChatFile(a.url, a.name)}
                  className="inline-flex items-center gap-1 border-l border-tide-light/12 px-2.5 py-1.5 text-[11px] text-tide-light hover:bg-tide-action/18 hover:text-tide-glacial transition-colors"
                  title={`Baixar ${a.name}`}
                >
                  <Download className="h-3 w-3" />
                  <span>Baixar</span>
                </button>
              </div>
            );
          })}
          {tab && (
            <a
              href={tab}
              target="_blank"
              rel="noopener noreferrer"
              className="chat-action-link inline-flex items-center gap-1.5 rounded-xl border border-tide-action/35 bg-tide-action/12 px-3 py-1.5 text-xs font-medium text-tide-glacial hover:border-tide-action/55 hover:bg-tide-action/22 transition-colors"
            >
              <ExternalLink className="h-3.5 w-3.5 shrink-0 text-tide-light" />
              Abrir em nova aba
            </a>
          )}
        </div>
      )}
      <ImageLightbox image={previewImage} onClose={() => setPreviewImage(null)} />
    </div>
  );
});
