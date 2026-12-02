import { Expand, X } from "lucide-react";
import { memo, useEffect, useRef, useState } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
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
  if (failed) return <details><summary>Diagrama inválido · ver código</summary><pre>{source}</pre></details>;
  return image ? <figure className="chat-diagram">
    <figcaption>Diagrama
      <button type="button" onClick={() => dialog.current?.showModal()}><Expand size={14} /> Ampliar</button>
    </figcaption>
    <img src={image} alt="Diagrama da resposta" />
    <dialog ref={dialog} aria-label="Diagrama ampliado">
      <header>Diagrama <button type="button" onClick={() => dialog.current?.close()}><X size={16} /> Fechar</button></header>
      <div className="diagram-scroll" tabIndex={0}><img src={image} alt="Diagrama em tamanho original" /></div>
    </dialog>
  </figure> : <span>Desenhando diagrama…</span>;
});

const components: Components = {
  table: ({ children }) => (
    <div className="chat-markdown-table" role="region" aria-label="Tabela da resposta" tabIndex={0}>
      <table>{children}</table>
    </div>
  ),
  pre: ({ node, children }) => {
    const code = node?.children[0];
    if (code?.type === "element" && code.tagName === "code" &&
        Array.isArray(code.properties.className) && code.properties.className.includes("language-mermaid")) {
      return <Diagram source={code.children.map(part => part.type === "text" ? part.value : "").join("")} />;
    }
    return <pre>{children}</pre>;
  },
  a: ({ href, children }) => href
    ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
    : <span title="Arquivo indisponível nesta resposta">{children} (link indisponível)</span>,
  img: ({ src, alt }) => src
    ? <img src={src} alt={alt || "Imagem da resposta"} loading="lazy" referrerPolicy="no-referrer" className="max-h-96 max-w-full rounded-lg object-contain" />
    : <span>{alt || "Imagem"} (arquivo indisponível)</span>,
};
const plugins = [remarkGfm];

export const ChatResponse = memo(function ChatResponse({ message }: { message: ChatMessage }) {
  const artifacts = artifactsOf(message);
  const tab = requestedTab(message);
  function resolveUrl(raw: string): string {
    const external = externalUrl(raw);
    if (external) return external;
    if (isArtifactUrl(raw, message.thread_id)) return raw;
    const attachmentPrefix = `/api/chats/${message.thread_id}/attachments/`;
    if (raw.startsWith(attachmentPrefix) && /^[\w-]+$/.test(raw.slice(attachmentPrefix.length))) return raw;
    let name: string;
    try { name = decodeURIComponent(raw.replaceAll("\\", "/").split("/").pop() ?? ""); }
    catch { return ""; }
    return artifacts.find(a => a.name === name)?.url ?? "";
  }
  return <div className="chat-markdown">
    <Markdown remarkPlugins={plugins} components={components} urlTransform={resolveUrl} skipHtml>{message.content}</Markdown>
    {artifacts.map(a => <a key={a.url} className="block" href={a.url} target="_blank" rel="noopener noreferrer">
      {a.mime_type.startsWith("image/") && !message.content.includes("![") &&
        <img src={a.url} className="max-h-64 max-w-full rounded-lg object-contain" loading="lazy" alt={a.name} />}
      {a.name}
    </a>)}
    {tab && <a className="block" href={tab} target="_blank" rel="noopener noreferrer">Abrir em nova aba</a>}
  </div>;
});
