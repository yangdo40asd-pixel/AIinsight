"""The public viewer serves current, curated documents after folder moves."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from backend.services.documents import project_docs


class ProjectDocumentsTests(unittest.TestCase):
    def test_relative_links_become_viewer_choices_and_external_links_remain(self):
        document = {'id': 'HOME', 'path': 'docs/portfolio/overview.md',
                    'content': '[구조](../design/architecture.md) [사이트](https://example.com) [목차](../README.md)'}
        other = {'id': 'ARCH', 'path': 'docs/design/architecture.md', 'title': '구조', 'content': '본문'}
        content, related = project_docs.prepare_document_view(document, [document, other])
        self.assertEqual([doc['id'] for doc in related], ['ARCH'])
        self.assertNotIn('../design/', content)
        self.assertNotIn('../README.md', content)
        self.assertIn('[사이트](https://example.com)', content)
        self.assertIn('목차', content)

    def test_public_documents_exist_and_exclude_internal_material(self):
        docs = project_docs.get_project_docs()
        self.assertEqual(len(docs), len(project_docs.PUBLIC_DOCUMENTS))
        self.assertEqual(len({doc['id'] for doc in docs}), len(docs))
        for doc in docs:
            self.assertTrue(doc['content'].strip())
            for internal_path in ('history/', 'plans/', 'reviews/', 'design/agent/', '.agents/', 'AGENTS'):
                self.assertNotIn(internal_path, doc['path'])

    def test_missing_document_is_visible_to_maintainers(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(project_docs, 'PROJECT_ROOT', Path(directory)):
                with self.assertLogs(project_docs.logger, level='ERROR') as logs:
                    self.assertEqual(project_docs.get_project_docs(), [])
        self.assertEqual(len(logs.output), len(project_docs.PUBLIC_DOCUMENTS))
