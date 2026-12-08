"""
Filesystem Actuator for Astra 2.0.

Provides controlled file reading, writing, and deletion within scoped user workspaces.
Enforces path safety checks and automated .bak file backups prior to file mutations.
"""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path
from typing import Any, Dict, Optional

from astra.actuators.base import BaseActuator
from astra.desktop.file_intelligence import FileIntelligence
from astra.security.gateway import validate_safe_path

logger = logging.getLogger(__name__)


class FilesystemActuator(BaseActuator):
    """
    Actuator for safe filesystem interactions.
    Handles filesystem_read, filesystem_write, filesystem_delete, file_search, document_read, and file_metadata.
    """

    name: str = "filesystem"

    def __init__(self, file_intelligence: Optional[FileIntelligence] = None) -> None:
        self.intelligence = file_intelligence or FileIntelligence()

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatches to specific filesystem action handler."""
        if tool_name == "filesystem_read":
            return await self.read_file(
                path=arguments.get("path", ""),
                start_line=arguments.get("start_line", 1),
                end_line=arguments.get("end_line"),
            )
        elif tool_name == "filesystem_write":
            return await self.write_file(
                path=arguments.get("path", ""),
                content=arguments.get("content", ""),
                mode=arguments.get("mode", "overwrite"),
            )
        elif tool_name == "filesystem_delete":
            return await self.delete_file(
                path=arguments.get("path", ""),
                backup_first=arguments.get("backup_first", True),
            )
        elif tool_name in ("file_search", "filesystem_search"):
            return await self.search_files(
                query=arguments.get("query", ""),
                search_path=arguments.get("search_path"),
                extension=arguments.get("extension"),
                max_results=int(arguments.get("max_results", 20)),
                search_content=bool(arguments.get("search_content", False)),
            )
        elif tool_name in ("document_read", "file_read_doc"):
            return await self.read_document(
                path=arguments.get("path", ""),
                max_chars=int(arguments.get("max_chars", 15000)),
                page_limit=arguments.get("page_limit"),
            )
        elif tool_name in ("file_metadata", "filesystem_metadata"):
            return await self.get_file_metadata(path=arguments.get("path", ""))
        else:
            raise ValueError(f"Unknown filesystem tool: {tool_name}")

    async def search_files(
        self,
        query: str,
        search_path: Optional[str] = None,
        extension: Optional[str] = None,
        max_results: int = 20,
        search_content: bool = False,
    ) -> Dict[str, Any]:
        """Searches for files matching query in safe user locations, or inside file content."""
        matches = await self.intelligence.search_files(
            query=query,
            search_path=search_path,
            extension=extension,
            max_results=max_results,
            search_content=search_content,
        )
        if search_content:
            summary = (
                f"Found {len(matches)} occurrence(s) containing '{query}':\n" + "\n".join(f"- {m['name']}:{m['line_number']}: {m['snippet']}" for m in matches[:10])
                if matches
                else f"No occurrences of '{query}' found inside files."
            )
        else:
            summary = (
                f"Found {len(matches)} file(s) matching '{query}':\n" + "\n".join(f"- {m['name']} ({m['size_human']}, {m['path']})" for m in matches[:10])
                if matches
                else f"No files found matching '{query}'."
            )
        return {
            "status": "success",
            "query": query,
            "count": len(matches),
            "files": matches,
            "summary": summary,
        }

    async def read_document(
        self,
        path: str,
        max_chars: int = 15000,
        page_limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Reads document content from TXT, MD, PDF, or DOCX safely."""
        return await self.intelligence.read_document(path=path, max_chars=max_chars, page_limit=page_limit)

    async def get_file_metadata(self, path: str) -> Dict[str, Any]:
        """Inspects file metadata and size attributes safely."""
        return await self.intelligence.get_file_metadata(path=path)

    async def read_file(
        self,
        path: str,
        start_line: Optional[int] = 1,
        end_line: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Reads content from a safe file with optional line bounds."""
        target = Path(path).expanduser().resolve()
        is_safe, reason = validate_safe_path(target)
        if not is_safe:
            return {"status": "error", "message": f"Path validation failed: {reason}", "path": str(target)}

        if not target.exists():
            return {"status": "error", "message": f"File does not exist: {target}", "path": str(target)}

        if not target.is_file():
            return {"status": "error", "message": f"Path is not a regular file: {target}", "path": str(target)}

        try:
            with open(target, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()

            total_lines = len(lines)
            start_idx = max(0, (start_line or 1) - 1)
            end_idx = min(total_lines, end_line) if end_line is not None else total_lines

            content = "".join(lines[start_idx:end_idx])
            return {
                "status": "success",
                "path": str(target),
                "start_line": start_idx + 1,
                "end_line": end_idx,
                "total_lines": total_lines,
                "content": content,
            }
        except Exception as e:
            return {"status": "error", "message": f"Read failed: {e}", "path": str(target)}

    async def write_file(
        self,
        path: str,
        content: str,
        mode: str = "overwrite",
    ) -> Dict[str, Any]:
        """Writes content to a file, creating a backup first if overwriting existing content."""
        target = Path(path).expanduser().resolve()
        is_safe, reason = validate_safe_path(target)
        if not is_safe:
            return {"status": "error", "message": f"Path validation failed: {reason}", "path": str(target)}

        backup_created: Optional[str] = None
        target.parent.mkdir(parents=True, exist_ok=True)

        if target.exists() and mode == "overwrite":
            bak_path = target.with_suffix(target.suffix + ".bak")
            try:
                shutil.copy2(target, bak_path)
                backup_created = str(bak_path)
            except Exception as e:
                logger.warning("Could not create backup of '%s': %s", target, e)

        try:
            write_mode = "a" if mode == "append" else "w"
            with open(target, write_mode, encoding="utf-8") as f:
                f.write(content)

            return {
                "status": "success",
                "path": str(target),
                "mode": mode,
                "bytes_written": len(content.encode("utf-8")),
                "backup_path": backup_created,
            }
        except Exception as e:
            return {"status": "error", "message": f"Write failed: {e}", "path": str(target)}

    async def delete_file(
        self,
        path: str,
        backup_first: bool = True,
    ) -> Dict[str, Any]:
        """Deletes a file, creating a .bak copy first if backup_first is True."""
        target = Path(path).expanduser().resolve()
        is_safe, reason = validate_safe_path(target)
        if not is_safe:
            return {"status": "error", "message": f"Path validation failed: {reason}", "path": str(target)}

        if not target.exists():
            return {"status": "error", "message": f"Target does not exist: {target}", "path": str(target)}

        backup_path: Optional[str] = None
        if backup_first and target.is_file():
            bak_target = target.with_suffix(target.suffix + ".bak")
            try:
                shutil.copy2(target, bak_target)
                backup_path = str(bak_target)
            except Exception as e:
                logger.warning("Could not create backup for deleted file '%s': %s", target, e)

        try:
            if target.is_file() or target.is_symlink():
                target.unlink()
            elif target.is_dir():
                shutil.rmtree(target)

            return {
                "status": "success",
                "path": str(target),
                "deleted": True,
                "backup_path": backup_path,
            }
        except Exception as e:
            return {"status": "error", "message": f"Delete failed: {e}", "path": str(target)}
