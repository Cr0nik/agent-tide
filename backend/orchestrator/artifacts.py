"""Files explicitly published by a provider for one chat response."""

import mimetypes
import re
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

BROWSER_INSTRUCTION = (
    "[Quando o usuário pedir para abrir uma aba ou um artefato, termine a resposta com "
    "uma linha [[abrir-aba:destino]], usando a URL https/http ou o nome do arquivo entregue.]\n"
)


def output_folder(db_path: Path, thread_id: str, message_id: str) -> Path:
    if not all(re.fullmatch(r"[\w-]+", part) for part in (thread_id, message_id)):
        raise ValueError("Identificador de artefato inválido.")
    return db_path.parent.resolve() / "attachments" / thread_id / "outputs" / message_id


def output_instructions(folder: Path, browser: bool) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    note = (
        "[Entregas visuais: para diagramas use um bloco de código mermaid. "
        "Quando o usuário solicitar gerar ou editar uma imagem com IA, use a ferramenta nativa da assinatura. "
        f"Salve uma cópia final de cada arquivo para o usuário diretamente em `{folder}`. "
        "Referencie os arquivos com links Markdown relativos pelo nome.]\n"
    )
    if browser:
        note += BROWSER_INSTRUCTION
    return note


def published_file(folder: Path, name: str) -> Path | None:
    if not name or name.startswith(".") or any(c in name for c in "/\\:\x00"):
        return None
    path = folder / name
    try:
        if path.resolve() == path and path.is_file():
            return path
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def collect_outputs(folder: Path, content: str, browser: bool, history: list[dict] | None = None) -> tuple[str, dict]:
    artifacts = []
    if folder.is_dir() and folder.resolve() == folder:
        for item in sorted(folder.iterdir()):
            path = published_file(folder, item.name)
            if path:
                mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                artifacts.append({
                    "name": path.name, "mime_type": mime,
                    "url": f"/api/chats/{folder.parent.parent.name}/artifacts/{folder.name}/{quote(path.name, safe='')}",
                })
    metadata = {"artifacts": artifacts} if artifacts else {}
    match = re.search(r"(?:^|\n)\[\[abrir-aba:([^\r\n]+?)\]\]\s*\Z", content)
    if match:
        destination = match[1].strip()
        content = content[:match.start()].rstrip()
        if browser:
            available = artifacts + [a for m in reversed(history or []) for a in m["metadata"].get("artifacts", [])]
            url = next((a["url"] for a in available if destination == a["url"] or unquote(destination) == a["name"]), "")
            if not url and re.fullmatch(r"https?://[^\s\\]+", destination, re.I):
                try:
                    if urlsplit(destination).hostname:
                        url = destination
                except ValueError:
                    pass
            if url:
                metadata["open_tab"] = url
    return content, metadata
