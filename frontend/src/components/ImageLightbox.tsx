import { Download, Maximize2, Minimize2, X } from "lucide-react";
import { memo, useEffect, useRef, useState } from "react";

export interface PreviewImage {
  src: string;
  name: string;
  alt?: string;
}

export function withDownloadParam(url: string): string {
  if (!url.startsWith("/api/")) return url;
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}download=1`;
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = filename || "imagem.png";
  anchor.style.display = "none";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 10_000);
}

/**
 * Download an image/file cleanly directly from the chat without navigating away.
 * Falls back to canvas export from an already-loaded <img> element if the local server restarted.
 */
export async function downloadChatFile(
  url: string,
  filename: string,
  loadedImageEl?: HTMLImageElement | null
): Promise<boolean> {
  const safeName = filename.trim() || "imagem.png";
  try {
    const res = await fetch(withDownloadParam(url), { cache: "force-cache" });
    if (res.ok) {
      const blob = await res.blob();
      triggerBlobDownload(blob, safeName);
      return true;
    }
  } catch {
    // Fallback below (e.g. cached <img> still in DOM after server restart, or cross-origin image)
  }

  if (loadedImageEl && loadedImageEl.complete && loadedImageEl.naturalWidth > 0) {
    try {
      const canvas = document.createElement("canvas");
      canvas.width = loadedImageEl.naturalWidth;
      canvas.height = loadedImageEl.naturalHeight;
      const ctx = canvas.getContext("2d");
      if (ctx) {
        ctx.drawImage(loadedImageEl, 0, 0);
        const blob = await new Promise<Blob | null>((resolve) =>
          canvas.toBlob(resolve, "image/png")
        );
        if (blob) {
          triggerBlobDownload(blob, safeName);
          return true;
        }
      }
    } catch {
      // Cross-origin tainted canvas -> fall through to anchor download
    }
  }

  const anchor = document.createElement("a");
  anchor.href = withDownloadParam(url);
  anchor.download = safeName;
  anchor.rel = "noopener noreferrer";
  anchor.style.display = "none";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  return false;
}

export const ImageLightbox = memo(function ImageLightbox({
  image,
  onClose,
}: {
  image: PreviewImage | null;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const [zoomed, setZoomed] = useState(false);
  const [downloading, setDownloading] = useState(false);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (image) {
      setZoomed(false);
      if (!dialog.open) dialog.showModal();
    } else if (dialog.open) {
      dialog.close();
    }
  }, [image]);

  if (!image) return null;

  const handleDownload = async () => {
    setDownloading(true);
    try {
      await downloadChatFile(image.src, image.name, imgRef.current);
    } finally {
      setDownloading(false);
    }
  };

  return (
    <dialog
      ref={dialogRef}
      aria-label={`Visualizar imagem ${image.name}`}
      onClose={onClose}
      onClick={(event) => {
        if (event.target === dialogRef.current) onClose();
      }}
      className="chat-image-lightbox"
    >
      <header className="chat-image-lightbox-header">
        <span className="truncate font-mono text-xs font-medium text-tide-glacial">
          {image.name}
        </span>
        <div className="flex shrink-0 items-center gap-1.5">
          <button
            type="button"
            onClick={() => setZoomed((z) => !z)}
            className="chat-lightbox-btn"
            title={zoomed ? "Ajustar à tela" : "Tamanho original (100%)"}
          >
            {zoomed ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
            <span>{zoomed ? "Ajustar" : "100%"}</span>
          </button>
          <button
            type="button"
            disabled={downloading}
            onClick={() => void handleDownload()}
            className="chat-lightbox-btn chat-lightbox-btn-primary"
            title={`Baixar ${image.name}`}
          >
            <Download className="h-3.5 w-3.5" />
            <span>{downloading ? "Baixando…" : "Baixar"}</span>
          </button>
          <button
            type="button"
            onClick={onClose}
            className="chat-lightbox-btn"
            aria-label="Fechar visualização"
            title="Fechar (Esc)"
          >
            <X className="h-3.5 w-3.5" />
            <span>Fechar</span>
          </button>
        </div>
      </header>
      <div
        className={`chat-image-lightbox-body ${zoomed ? "is-zoomed" : ""}`}
        tabIndex={0}
      >
        <img
          ref={imgRef}
          src={image.src}
          alt={image.alt || image.name}
          onClick={() => setZoomed((z) => !z)}
          title={zoomed ? "Clique para ajustar à tela" : "Clique para ampliar em tamanho original"}
          className={zoomed ? "is-zoomed" : ""}
        />
      </div>
    </dialog>
  );
});
