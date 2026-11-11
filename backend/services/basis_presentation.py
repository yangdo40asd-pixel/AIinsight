"""Shared display labels; formatting never promotes an unknown accounting basis."""
from typing import Any


def basis_label(value: Any) -> str:
    return {'CFS': '연결(CFS)', 'OFS': '별도(OFS)'}.get(str(value or '').upper(), '미확인')


def basis_source_label(row: dict[str, Any]) -> str:
    basis = str(row.get('basis') or '').upper()
    if basis not in {'CFS', 'OFS'}:
        return '미확인'
    proof = row.get('basisEvidence') or {}
    if not isinstance(proof, dict):
        return '근거 미기록'
    if proof.get('status') == 'conflict' or proof.get('basis') not in (None, '', basis):
        return '근거 불일치'
    source_id = proof.get('sourceId')
    if proof.get('status') == 'confirmed' and isinstance(source_id, str) and source_id.strip():
        return source_id.strip()
    return '근거 미기록'


def basis_sources_caption(rows: list[dict[str, Any]]) -> str:
    return '기준 근거 · ' + ' / '.join(f"{row.get('period', '-')}: {basis_source_label(row)}" for row in rows)
