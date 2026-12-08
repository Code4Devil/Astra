"""
File Intelligence Module for Astra 2.0.

Provides safe local file discovery, metadata inspection, and multi-format document reading:
- Safe filename and metadata search (safe user directories only: Documents, Downloads, Desktop, workspace)
- Strict privacy guardrails: strictly excludes credentials, SSH keys, .env, browser profiles, and hidden system files
- Document extraction:
  - TXT, Markdown, code, JSON, CSV
  - PDF via native pdftotext (poppler-utils)
  - DOCX via native zipfile & XML element tree (zero external dependencies)
- Directory monitoring helper for safe file arrival notifications.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import fnmatch
import logging
import os
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional, Tuple
import zipfile
import xml.etree.ElementTree as ET

from astra.security.gateway import validate_safe_path

logger = logging.getLogger("astra.desktop.files")

# Sensitive files and directories that must NEVER be indexed or read
SENSITIVE_PATTERNS = {
    ".env*",
    "*id_rsa*",
    "*id_ed25519*",
    "*id_ecdsa*",
    "*id_dsa*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.kdbx",
    "*token.json",
    "*credentials.json",
    "*client_secret*",
    ".bash_history",
    ".zsh_history",
}

SENSITIVE_DIR_NAMES = {
    ".ssh",
    ".gnupg",
    ".pki",
    ".aws",
    ".azure",
    ".kube",
    ".docker",
    ".mozilla",
    ".zen",
    "google-chrome",
    "chromium",
    "BraveSoftware",
    "cookies",
    "sessionstore-backups",
    "node_modules",
    ".git",
    "__pycache__",
    ".venv",
    ".cache",
}

DOCUMENT_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".pdf",
    ".docx",
    ".py",
    ".json",
    ".csv",
    ".log",
    ".yaml",
    ".yml",
    ".toml",
    ".sh",
    ".html",
}


def is_sensitive_path(path: Path) -> Tuple[bool, str]:
    """Checks if a path targets sensitive credentials, keys, or browser profiles."""
    name = path.name.lower()

    # Check directory components first
    for part in path.parts:
        if part.lower() in SENSITIVE_DIR_NAMES:
            return True, f"File resides in sensitive directory '{part}'"

    # Check filename patterns
    for pat in SENSITIVE_PATTERNS:
        if fnmatch.fnmatch(name, pat):
            return True, f"File matches sensitive credential pattern '{pat}'"

    return False, ""


def format_file_size(size_bytes: int) -> str:
    """Formats bytes into human-readable string."""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    elif size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    else:
        return f"{size_bytes / (1024 * 1024 * 1024):.1f} GB"


class FileIntelligence:
    """
    Safe file discovery, document parsing, and metadata inspection service.
    """

    def __init__(
        self,
        default_search_roots: Optional[List[Path]] = None,
        pdftotext_bin: Optional[str] = None,
    ) -> None:
        home = Path.home()
        self.default_roots = default_search_roots or [
            home / "Documents",
            home / "Downloads",
            home / "Desktop",
            home / "Desktop" / "Astra",
        ]
        self.pdftotext_bin = pdftotext_bin or shutil.which("pdftotext")

    def _get_safe_roots(self) -> List[Path]:
        """Filters to directories that actually exist."""
        return [r for r in self.default_roots if r.exists() and r.is_dir()]

    # --------------------------------------------------------------------------
    # Search
    # --------------------------------------------------------------------------

    async def search_files(
        self,
        query: str,
        search_path: Optional[str] = None,
        extension: Optional[str] = None,
        max_results: int = 20,
        search_content: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Searches for files by name/glob pattern in safe directories,
        or inside file contents if search_content=True.
        """
        if search_content:
            return await self.search_content(
                query=query,
                search_path=search_path,
                extension=extension,
                max_results=max_results,
            )

        loop = asyncio.get_running_loop()

        def _sync_search() -> List[Dict[str, Any]]:
            roots = [Path(search_path).expanduser().resolve()] if search_path else self._get_safe_roots()
            clean_query = query.strip()
            pattern = f"*{clean_query}*" if not any(c in clean_query for c in "*?[]") else clean_query
            ext_filter = f".{extension.lstrip('.').lower()}" if extension else None

            matches: List[Dict[str, Any]] = []

            for root in roots:
                is_safe, reason = validate_safe_path(root)
                if not is_safe:
                    continue

                for dirpath, dirnames, filenames in os.walk(root):
                    curr_dir = Path(dirpath)

                    # Prune sensitive directories from traversing
                    dirnames[:] = [
                        d for d in dirnames
                        if not d.startswith(".")
                        and d.lower() not in SENSITIVE_DIR_NAMES
                    ]

                    for f in filenames:
                        # Skip hidden files
                        if f.startswith("."):
                            continue

                        file_path = curr_dir / f

                        # Check sensitive pattern
                        is_sens, _ = is_sensitive_path(file_path)
                        if is_sens:
                            continue

                        # Check extension
                        file_ext = file_path.suffix.lower()
                        if ext_filter and file_ext != ext_filter:
                            continue

                        # Check query pattern match (case-insensitive)
                        if fnmatch.fnmatch(f.lower(), pattern.lower()):
                            try:
                                stat = file_path.stat()
                                matches.append({
                                    "name": f,
                                    "path": str(file_path),
                                    "extension": file_ext,
                                    "size_bytes": stat.st_size,
                                    "size_human": format_file_size(stat.st_size),
                                    "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                                    "is_document": file_ext in DOCUMENT_EXTENSIONS,
                                })
                            except Exception:
                                pass

                            if len(matches) >= max_results:
                                return matches

            return matches

        return await loop.run_in_executor(None, _sync_search)

    async def search_content(
        self,
        query: str,
        search_path: Optional[str] = None,
        extension: Optional[str] = None,
        max_results: int = 15,
        max_file_size_bytes: int = 5 * 1024 * 1024,
    ) -> List[Dict[str, Any]]:
        """
        Searches INSIDE the text content of files across safe directories (safe grep).
        Returns matching file paths, line numbers, and snippets.
        """
        loop = asyncio.get_running_loop()

        def _sync_search_content() -> List[Dict[str, Any]]:
            roots = [Path(search_path).expanduser().resolve()] if search_path else self._get_safe_roots()
            clean_query = query.strip().lower()
            ext_filter = f".{extension.lstrip('.').lower()}" if extension else None
            matches: List[Dict[str, Any]] = []

            for root in roots:
                is_safe, reason = validate_safe_path(root)
                if not is_safe:
                    continue

                for dirpath, dirnames, filenames in os.walk(root):
                    curr_dir = Path(dirpath)
                    dirnames[:] = [
                        d for d in dirnames
                        if not d.startswith(".")
                        and d.lower() not in SENSITIVE_DIR_NAMES
                    ]

                    for f in filenames:
                        if f.startswith("."):
                            continue

                        file_path = curr_dir / f
                        is_sens, _ = is_sensitive_path(file_path)
                        if is_sens:
                            continue

                        file_ext = file_path.suffix.lower()
                        if ext_filter and file_ext != ext_filter:
                            continue

                        if file_ext not in DOCUMENT_EXTENSIONS:
                            continue

                        try:
                            stat = file_path.stat()
                            if stat.st_size > max_file_size_bytes or stat.st_size == 0:
                                continue

                            if file_ext in (".txt", ".md", ".markdown", ".py", ".json", ".csv", ".log", ".yaml", ".yml", ".toml", ".sh", ".html"):
                                with open(file_path, "r", encoding="utf-8", errors="ignore") as fp:
                                    for line_no, line in enumerate(fp, 1):
                                        if clean_query in line.lower():
                                            matches.append({
                                                "name": f,
                                                "path": str(file_path),
                                                "line_number": line_no,
                                                "snippet": line.strip()[:200],
                                                "size_human": format_file_size(stat.st_size),
                                            })
                                            if len(matches) >= max_results:
                                                return matches
                        except Exception:
                            pass

            return matches

        return await loop.run_in_executor(None, _sync_search_content)

    # --------------------------------------------------------------------------
    # Metadata
    # --------------------------------------------------------------------------

    async def get_file_metadata(self, path: str) -> Dict[str, Any]:
        """
        Inspects detailed file attributes, size, line count, and timestamps safely.
        """
        target = Path(path).expanduser().resolve()
        is_safe, reason = validate_safe_path(target)
        if not is_safe:
            return {"status": "error", "message": f"Path safety error: {reason}", "path": str(target)}

        is_sens, sens_reason = is_sensitive_path(target)
        if is_sens:
            return {"status": "error", "message": f"Access denied: {sens_reason}", "path": str(target)}

        if not target.exists():
            return {"status": "error", "message": f"File does not exist: {target}", "path": str(target)}

        try:
            stat = target.stat()
            ext = target.suffix.lower()
            is_doc = ext in DOCUMENT_EXTENSIONS

            meta: Dict[str, Any] = {
                "status": "success",
                "name": target.name,
                "path": str(target),
                "extension": ext,
                "is_dir": target.is_dir(),
                "is_file": target.is_file(),
                "size_bytes": stat.st_size,
                "size_human": format_file_size(stat.st_size),
                "created_at": datetime.fromtimestamp(stat.st_ctime, timezone.utc).isoformat(),
                "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                "accessed_at": datetime.fromtimestamp(stat.st_atime, timezone.utc).isoformat(),
                "permissions_octal": oct(stat.st_mode)[-3:],
                "is_document": is_doc,
            }

            # If plain text, sample line count quickly
            if is_doc and ext not in (".pdf", ".docx") and stat.st_size < 5 * 1024 * 1024:
                try:
                    with open(target, "r", encoding="utf-8", errors="ignore") as f:
                        line_count = sum(1 for _ in f)
                    meta["line_count"] = line_count
                except Exception:
                    pass

            return meta
        except Exception as e:
            return {"status": "error", "message": f"Failed reading file metadata: {e}", "path": str(target)}

    # --------------------------------------------------------------------------
    # Document Reading (TXT, MD, PDF, DOCX)
    # --------------------------------------------------------------------------

    async def read_document(
        self,
        path: str,
        max_chars: int = 15000,
        page_limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Reads and parses content from a document (TXT, Markdown, PDF, or DOCX).
        Enforces maximum character bounds to protect LLM context windows.
        """
        target = Path(path).expanduser().resolve()
        is_safe, reason = validate_safe_path(target)
        if not is_safe:
            return {"status": "error", "message": f"Path safety error: {reason}", "path": str(target)}

        is_sens, sens_reason = is_sensitive_path(target)
        if is_sens:
            return {"status": "error", "message": f"Access denied: {sens_reason}", "path": str(target)}

        if not target.exists():
            return {"status": "error", "message": f"File does not exist: {target}", "path": str(target)}

        if not target.is_file():
            return {"status": "error", "message": f"Path is not a regular file: {target}", "path": str(target)}

        ext = target.suffix.lower()

        # 1. PDF Documents
        if ext == ".pdf":
            return await self._read_pdf(target, max_chars=max_chars, page_limit=page_limit)

        # 2. DOCX Word Documents
        elif ext == ".docx":
            return await self._read_docx(target, max_chars=max_chars)

        # 3. Plain Text, Markdown, Code, JSON, CSV
        else:
            return await self._read_text(target, max_chars=max_chars)

    async def _read_text(self, target: Path, max_chars: int) -> Dict[str, Any]:
        """Reads plain text, markdown, or code file with encoding fallback."""
        loop = asyncio.get_running_loop()

        def _sync_read() -> Dict[str, Any]:
            content = ""
            for encoding in ("utf-8", "latin-1", "cp1252"):
                try:
                    with open(target, "r", encoding=encoding, errors="replace") as f:
                        content = f.read(max_chars + 1)
                    break
                except Exception:
                    continue

            is_truncated = len(content) > max_chars
            final_content = content[:max_chars]

            return {
                "status": "success",
                "file_type": "text/markdown" if target.suffix.lower() in (".md", ".markdown") else "text/plain",
                "path": str(target),
                "name": target.name,
                "char_count": len(final_content),
                "truncated": is_truncated,
                "content": final_content,
                "summary": f"Read {len(final_content)} characters from '{target.name}'" + (" (truncated)" if is_truncated else "."),
            }

        return await loop.run_in_executor(None, _sync_read)

    async def _read_docx(self, target: Path, max_chars: int) -> Dict[str, Any]:
        """Parses DOCX Word document paragraphs using built-in zipfile and XML parser."""
        loop = asyncio.get_running_loop()

        def _sync_docx() -> Dict[str, Any]:
            try:
                with zipfile.ZipFile(target, "r") as z:
                    if "word/document.xml" not in z.namelist():
                        return {"status": "error", "message": "Invalid DOCX: missing word/document.xml", "path": str(target)}
                    xml_content = z.read("word/document.xml")

                tree = ET.fromstring(xml_content)
                ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                paragraphs: List[str] = []

                for p in tree.iterfind(".//w:p", ns):
                    texts = [node.text for node in p.iterfind(".//w:t", ns) if node.text]
                    if texts:
                        para_str = "".join(texts).strip()
                        if para_str:
                            paragraphs.append(para_str)

                full_text = "\n\n".join(paragraphs)
                is_truncated = len(full_text) > max_chars
                final_content = full_text[:max_chars]

                return {
                    "status": "success",
                    "file_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    "path": str(target),
                    "name": target.name,
                    "paragraph_count": len(paragraphs),
                    "char_count": len(final_content),
                    "truncated": is_truncated,
                    "content": final_content,
                    "summary": f"Extracted {len(paragraphs)} paragraph(s) ({len(final_content)} chars) from DOCX '{target.name}'" + (" (truncated)" if is_truncated else "."),
                }
            except Exception as e:
                logger.error("Error parsing DOCX '%s': %s", target, e)
                return {"status": "error", "message": f"DOCX parsing failed: {e}", "path": str(target)}

        return await loop.run_in_executor(None, _sync_docx)

    async def _read_pdf(
        self,
        target: Path,
        max_chars: int,
        page_limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Extracts text from PDF document using pdftotext (poppler-utils)."""
        if not self.pdftotext_bin:
            return {
                "status": "error",
                "message": "pdftotext utility not found on system. Please ensure poppler is installed.",
                "path": str(target),
            }

        cmd = [self.pdftotext_bin, "-layout"]
        if page_limit and page_limit > 0:
            cmd.extend(["-f", "1", "-l", str(page_limit)])
        cmd.extend([str(target), "-"])

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=10.0)

            if proc.returncode != 0:
                err_msg = stderr.decode("utf-8", errors="ignore").strip()
                return {"status": "error", "message": f"pdftotext exited with {proc.returncode}: {err_msg}", "path": str(target)}

            raw_text = stdout.decode("utf-8", errors="ignore").strip()
            is_truncated = len(raw_text) > max_chars
            final_content = raw_text[:max_chars]

            return {
                "status": "success",
                "file_type": "application/pdf",
                "path": str(target),
                "name": target.name,
                "char_count": len(final_content),
                "truncated": is_truncated,
                "content": final_content,
                "summary": f"Extracted {len(final_content)} characters from PDF '{target.name}'" + (" (truncated)" if is_truncated else "."),
            }
        except asyncio.TimeoutError:
            return {"status": "error", "message": "PDF text extraction timed out after 10s.", "path": str(target)}
        except Exception as e:
            return {"status": "error", "message": f"Failed reading PDF: {e}", "path": str(target)}
