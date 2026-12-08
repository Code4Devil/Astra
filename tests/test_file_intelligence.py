"""
Unit Tests for Phase 4: File Intelligence & Document Reading in Astra 2.0.
"""

import asyncio
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
import zipfile

from astra.actuators.filesystem import FilesystemActuator
from astra.brain.reasoning import ReasoningEngine
from astra.desktop.file_intelligence import (
    FileIntelligence,
    format_file_size,
    is_sensitive_path,
)


class TestFileIntelligence(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

        # Create safe test directory structure
        (self.root / "docs").mkdir()
        (self.root / "code").mkdir()
        (self.root / ".ssh").mkdir()  # Sensitive directory to test exclusion

        # Safe files
        (self.root / "docs" / "readme.md").write_text("# Astra Assistant\nVoice AI system.")
        (self.root / "docs" / "report_2026.txt").write_text("Quarterly engineering overview.")
        (self.root / "code" / "main.py").write_text("print('hello world')")

        # Sensitive files (must be excluded)
        (self.root / ".ssh" / "id_rsa").write_text("FAKE_PRIVATE_KEY")
        (self.root / "docs" / ".env").write_text("SECRET_KEY=12345")
        (self.root / "docs" / "server.key").write_text("FAKE_CERT_KEY")

        self.intel = FileIntelligence(default_search_roots=[self.root])

    def tearDown(self):
        self.tmp.cleanup()

    def test_sensitive_path_detection(self):
        """Verifies identification and blocking of sensitive files and directories."""
        is_sens, reason = is_sensitive_path(Path("/home/user/.ssh/id_rsa"))
        self.assertTrue(is_sens)
        self.assertIn("sensitive directory", reason)

        is_sens, reason = is_sensitive_path(Path("/home/user/project/.env"))
        self.assertTrue(is_sens)
        self.assertIn(".env", reason)

        is_sens, reason = is_sensitive_path(Path("/home/user/project/cert.pem"))
        self.assertTrue(is_sens)

        is_sens, _ = is_sensitive_path(Path("/home/user/Documents/report.pdf"))
        self.assertFalse(is_sens)

    def test_format_file_size(self):
        self.assertEqual(format_file_size(500), "500 B")
        self.assertEqual(format_file_size(2048), "2.0 KB")
        self.assertEqual(format_file_size(5 * 1024 * 1024), "5.0 MB")

    async def test_search_files_excludes_sensitive(self):
        """Verifies file search excludes hidden files and sensitive credentials."""
        results = await self.intel.search_files(query="", search_path=str(self.root))
        filenames = [r["name"] for r in results]

        self.assertIn("readme.md", filenames)
        self.assertIn("report_2026.txt", filenames)
        self.assertIn("main.py", filenames)

        # Must NOT include sensitive files
        self.assertNotIn("id_rsa", filenames)
        self.assertNotIn(".env", filenames)
        self.assertNotIn("server.key", filenames)

    async def test_search_files_with_extension_filter(self):
        """Verifies extension filtering in file search."""
        md_results = await self.intel.search_files(query="", search_path=str(self.root), extension="md")
        self.assertEqual(len(md_results), 1)
        self.assertEqual(md_results[0]["name"], "readme.md")

        py_results = await self.intel.search_files(query="main", search_path=str(self.root), extension="py")
        self.assertEqual(len(py_results), 1)
        self.assertEqual(py_results[0]["name"], "main.py")

    async def test_search_file_content(self):
        """Verifies searching inside the text content of files."""
        results = await self.intel.search_content("Quarterly engineering", search_path=str(self.root))
        self.assertGreaterEqual(len(results), 1)
        self.assertEqual(results[0]["name"], "report_2026.txt")
        self.assertIn("Quarterly engineering overview", results[0]["snippet"])

    async def test_read_text_and_markdown(self):
        """Verifies reading plain text and markdown documents."""
        res_md = await self.intel.read_document(str(self.root / "docs" / "readme.md"))
        self.assertEqual(res_md["status"], "success")
        self.assertIn("Astra Assistant", res_md["content"])
        self.assertEqual(res_md["file_type"], "text/markdown")

    async def test_read_docx_extraction(self):
        """Creates a valid DOCX archive and tests native paragraph extraction."""
        docx_path = self.root / "docs" / "test_doc.docx"

        # Build minimal valid DOCX XML in memory
        doc_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
    <w:body>
        <w:p><w:r><w:t>Project Specification</w:t></w:r></w:p>
        <w:p><w:r><w:t>This is an automated test of Astra DOCX intelligence.</w:t></w:r></w:p>
    </w:body>
</w:document>"""

        with zipfile.ZipFile(docx_path, "w") as z:
            z.writestr("word/document.xml", doc_xml)

        res = await self.intel.read_document(str(docx_path))
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["paragraph_count"], 2)
        self.assertIn("Project Specification", res["content"])
        self.assertIn("automated test", res["content"])

    async def test_read_pdf_with_pdftotext(self):
        """Tests PDF text extraction with mocked pdftotext subprocess."""
        fake_pdf = self.root / "docs" / "sample.pdf"
        fake_pdf.write_bytes(b"%PDF-1.4 Fake PDF Content")

        with patch("asyncio.create_subprocess_exec") as mock_exec:
            mock_proc = AsyncMock()
            mock_proc.returncode = 0
            mock_proc.communicate.return_value = (b"Quarterly Financial Summary\nRevenue: $1.2M", b"")
            mock_exec.return_value = mock_proc

            res = await self.intel.read_document(str(fake_pdf))
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["file_type"], "application/pdf")
            self.assertIn("Quarterly Financial Summary", res["content"])

    async def test_sensitive_file_read_blocked(self):
        """Ensures attempts to read sensitive files are rejected."""
        res = await self.intel.read_document(str(self.root / "docs" / ".env"))
        self.assertEqual(res["status"], "error")
        self.assertIn("Access denied", res["message"])

    async def test_get_file_metadata(self):
        """Tests reading file metadata attributes."""
        meta = await self.intel.get_file_metadata(str(self.root / "docs" / "readme.md"))
        self.assertEqual(meta["status"], "success")
        self.assertEqual(meta["name"], "readme.md")
        self.assertEqual(meta["extension"], ".md")
        self.assertGreater(meta["size_bytes"], 0)
        self.assertTrue(meta["is_document"])


class TestFilesystemActuatorFileIntelligence(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "test.txt").write_text("Hello Astra!")

        self.actuator = FilesystemActuator()

    def tearDown(self):
        self.tmp.cleanup()

    async def test_actuator_file_search(self):
        with patch.object(self.actuator.intelligence, "search_files", new_callable=AsyncMock) as mock_search:
            mock_search.return_value = [
                {"name": "test.txt", "path": "/fake/test.txt", "size_human": "12 B"}
            ]
            res = await self.actuator.execute("file_search", {"query": "test"})
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["count"], 1)
            mock_search.assert_called_with(query="test", search_path=None, extension=None, max_results=20, search_content=False)

    async def test_actuator_document_read(self):
        with patch.object(self.actuator.intelligence, "read_document", new_callable=AsyncMock) as mock_read:
            mock_read.return_value = {
                "status": "success",
                "content": "Document text",
                "name": "notes.md",
            }
            res = await self.actuator.execute("document_read", {"path": "/fake/notes.md"})
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["content"], "Document text")


class TestReasoningFileToolSelection(unittest.TestCase):
    def setUp(self):
        self.engine = ReasoningEngine(llm_provider=MagicMock(), security_gateway=MagicMock())

    def test_file_tool_selection_queries(self):
        test_cases = [
            ("find my pdf files", "file_search"),
            ("where is invoice.docx", "file_search"),
            ("read the document report.pdf", "document_read"),
            ("what does summary.md say?", "document_read"),
            ("check metadata and size of data.db", "file_metadata"),
        ]
        for query, expected_tool in test_cases:
            tools = self.engine.select_tools_for_turn(query)
            self.assertIsNotNone(tools, f"No tools selected for query: {query}")
            tool_names = [t["function"]["name"] for t in tools]
            self.assertIn(expected_tool, tool_names, f"Expected '{expected_tool}' for '{query}'")


if __name__ == "__main__":
    unittest.main()
