"""
Main Entry Point for the Python · NiceGUI · FastAPI Single-Stack Application (`main.py`).
Integrates:
- FastAPI Backend (`backend.app`) with REST endpoints (`/api/chat`, `/api/themes`, `/api/export/{result_id}`, etc.)
- NiceGUI Frontend (`frontend.components.*`) with Responsive Split-Screen Conversational UX & Full-Width Mobile Overlay Canvas (`UI02`)
- SQLAlchemy 2.x / MariaDB 11.4 LTS Repository Interface with automatic In-Memory fallback (`db.*`)

Usage (Local Windows / Linux / macOS):
  python main.py
"""
from __future__ import annotations
import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from backend.app import app as fastapi_app
from db.session import db_manager

try:
    from nicegui import app as nicegui_app, ui
    from frontend.styles import CUSTOM_CSS
    from frontend.components.header import render_header
    from frontend.components.chat_view import ChatViewController
    from frontend.components.canvas_panel import CanvasPanelController
    from frontend.components.source_drawer import SourceDrawerController
    from frontend.components.docs_modal import DocsModalController
    from frontend.components.history_drawer import HistoryDrawerController
    HAS_NICEGUI = True
except ImportError:
    HAS_NICEGUI = False


def register_nicegui_pages() -> None:
    if not HAS_NICEGUI:
        return

    # Mount FastAPI REST routes onto NiceGUI's underlying FastAPI app
    if fastapi_app is not None:
        for route in fastapi_app.routes:
            path = getattr(route, "path", "")
            if path.startswith("/api/"):
                nicegui_app.router.routes.append(route)

    @ui.page("/")
    def index_page() -> None:
        ui.add_head_html(CUSTOM_CSS)
        db_manager.initialize()

        client_id = getattr(getattr(ui.context, "client", None), "id", None)
        session_id = f"sess-{client_id}" if client_id else None

        source_drawer = SourceDrawerController()
        docs_modal = DocsModalController()
        canvas_ctrl = CanvasPanelController(on_open_source=source_drawer.open_source)
        history_drawer_ref: list[HistoryDrawerController] = []

        def _close_history() -> None:
            if history_drawer_ref:
                history_drawer_ref[0].close()

        def _open_canvas_and_close_history(result_obj: dict, preferred_tab: str | None = None) -> None:
            _close_history()
            canvas_ctrl.open_result(result_obj, preferred_tab)

        chat_ctrl = ChatViewController(
            on_open_canvas=_open_canvas_and_close_history,
            on_open_source=source_drawer.open_source,
            is_canvas_visible=lambda: bool(canvas_ctrl.root_box and canvas_ctrl.root_box.visible),
            session_id=session_id,
            on_close_canvas=canvas_ctrl.close,
            on_close_history=_close_history,
        )

        history_drawer = HistoryDrawerController(
            session_id=chat_ctrl.session_id,
            on_select_conversation=chat_ctrl.restore_conversation,
            on_open_docs=docs_modal.open_modal,
            is_loading=lambda: chat_ctrl.is_loading,
            get_active_conversation_id=lambda: chat_ctrl.conversation_id,
        )
        history_drawer_ref.append(history_drawer)

        def _handle_upload(e: object) -> None:
            chat_ctrl.is_uploading = True
            try:
                fname = str(getattr(e, "name", "") or "attachment.txt")
                content_obj = getattr(e, "content", None)
                raw_bytes = content_obj.read() if hasattr(content_obj, "read") else b""
                if isinstance(raw_bytes, str):
                    raw_bytes = raw_bytes.encode("utf-8")
                chat_ctrl.add_uploaded_attachment(fname, raw_bytes)
            finally:
                chat_ctrl.is_uploading = False
                if file_uploader is not None and hasattr(file_uploader, "reset"):
                    file_uploader.reset()

        # Hidden single-instance file uploader outside stream_box (P08-20)
        file_uploader = (
            ui.upload(on_upload=_handle_upload, auto_upload=True, multiple=True)
            .props('accept=".txt,.md"')
            .classes("hidden")
        )

        def _reset_to_home() -> None:
            chat_ctrl.reset_chat()
            canvas_ctrl.close()
            history_drawer.close()

        render_header(
            on_open_docs=docs_modal.open_modal,
            on_new_chat=_reset_to_home,
            on_go_home=_reset_to_home,
            on_toggle_history=history_drawer.toggle,
        )

        # Split-Screen Main Workspace (Responsive: full-width overlay on <1024px mobile, side-by-side on >=1024px desktop)
        with ui.row().classes("relative w-full h-[calc(100dvh-60px)] no-wrap overflow-hidden bg-slate-50"):
            # Left Column: Chat Stream + Input Bar
            with ui.column().classes("flex-1 min-w-0 h-full min-h-0 flex flex-col overflow-hidden"):
                context_bar = ui.row().classes(
                    "w-full px-4 sm:px-6 py-2 bg-teal-50/70 border-b border-teal-100 items-center gap-2 shrink-0 flex-wrap"
                )
                context_bar.set_visibility(False)

                stream_box = ui.column().classes(
                    "w-full max-w-4xl mx-auto flex-1 min-h-0 overflow-y-auto overscroll-contain px-4 sm:px-6 py-4 gap-2 chat-scroll-area"
                )

                # Bottom Question Input Bar (Shown during active conversation; hidden on initial landing hero)
                bottom_input_bar = ui.column().classes(
                    "w-full px-4 sm:px-6 py-3 bg-white border-t border-slate-200 items-center justify-center shrink-0 gap-1.5"
                )
                with bottom_input_bar:
                    bottom_attachment_bar = ui.column().classes("w-full max-w-4xl")
                    bottom_attachment_bar.set_visibility(False)
                    with ui.row().classes("w-full max-w-4xl items-center gap-2"):
                        ui.button(
                            icon="add",
                            on_click=chat_ctrl.trigger_file_picker,
                        ).props("flat round dense").classes(
                            "w-9 h-9 rounded-full border border-slate-200 text-slate-500 hover:text-[#008e96] hover:bg-teal-50 shrink-0"
                        )
                        input_field = (
                            ui.input(
                                placeholder="예: 반도체 관련 기업들은 어떤 차이가 있어?"
                            )
                            .props("outlined dense rounded")
                            .classes("flex-1 text-sm bg-slate-50")
                        )
                        input_field.on("keydown.enter", lambda: chat_ctrl.send_prompt())
                        ui.button(
                            "질문하기",
                            icon="send",
                            on_click=lambda: chat_ctrl.send_prompt(),
                        ).props("unelevated no-caps").classes(
                            "bg-[#008e96] hover:bg-[#00747b] text-white text-xs font-bold px-4 py-2 rounded-xl"
                        )

            # Right Column: Responsive Slide-Over Analysis Canvas (full-screen overlay above q-header on mobile/tablet, 520px sidebar on desktop)
            canvas_box = ui.column().classes(
                "mobile-canvas-overlay fixed inset-0 z-[2100] w-full h-[100dvh] lg:static lg:z-auto lg:w-[520px] lg:max-w-[48vw] lg:h-full border-l border-slate-200 bg-white flex flex-col overflow-hidden shrink-0 shadow-xl"
            )
            canvas_box.set_visibility(False)
            canvas_ctrl.bind_container(canvas_box)

        chat_ctrl.bind_containers(
            context_bar=context_bar,
            stream_box=stream_box,
            input_field=input_field,
            bottom_input_bar=bottom_input_bar,
            bottom_attachment_bar=bottom_attachment_bar,
            file_uploader=file_uploader,
        )


def _run_stdlib_preview_server(port: int) -> None:
    """Fallback stdlib HTTP server for container environments without nicegui installed."""
    import asyncio
    import json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs, unquote, urlparse, quote
    from backend.adapters.catalog import THEMES, COMPANIES_LIST as COMPANIES
    from backend.services.orchestrator import process_chat_message
    from backend.services.excel_exporter import export_report_excel_or_csv
    from backend.app import get_project_docs
    from db.repositories import analysis_result_repo, conversation_repo

    PREVIEW_HTML = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>테마주 인사이트 리서치 — Python · NiceGUI · FastAPI</title>
<script src="https://cdn.tailwindcss.com"></script>
<link href="https://fonts.googleapis.com/icon?family=Material+Icons" rel="stylesheet"/>
</head>
<body class="bg-slate-50 text-slate-900 h-screen overflow-hidden flex flex-col">
  <header class="bg-white border-b border-slate-200/80 px-6 py-3 flex items-center justify-between shrink-0">
    <button onclick="resetHome()" class="flex items-center gap-2.5 px-2 py-1 rounded-xl hover:bg-slate-100/80 transition-colors cursor-pointer">
      <span class="material-icons text-[#14b8a6]" style="font-size:26px;">bar_chart</span>
      <span class="text-base sm:text-lg font-extrabold text-slate-900 tracking-tight">테마주 인사이트</span>
    </button>
    <div class="flex items-center gap-2">
      <button onclick="toggleDrawer()" class="flex items-center gap-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-100 px-3 py-1.5 rounded-xl">
        <span class="material-icons" style="font-size:16px;">history</span>
        <span>기록</span>
      </button>
      <button onclick="resetHome()" class="flex items-center gap-1.5 text-xs font-semibold text-slate-700 bg-white hover:bg-slate-50 border border-slate-200 px-3.5 py-1.5 rounded-xl">
        <span class="material-icons" style="font-size:16px;">add_circle_outline</span>
        <span>새 대화</span>
      </button>
    </div>
  </header>

  <div id="drawer" class="hidden fixed inset-y-0 left-0 w-72 bg-white border-r border-slate-200 p-4 z-50 flex flex-col justify-between shadow-lg">
    <div class="flex flex-col flex-1 min-h-0 gap-3 overflow-hidden">
      <div class="flex items-center justify-between pb-2 border-b border-slate-200">
        <div class="flex items-center gap-2">
          <span class="material-icons text-[#008e96]" style="font-size:18px;">history</span>
          <span class="text-sm font-extrabold text-slate-900">대화 기록</span>
        </div>
        <button onclick="toggleDrawer()" class="text-slate-400 hover:text-slate-700">
          <span class="material-icons" style="font-size:18px;">close</span>
        </button>
      </div>
      <p class="text-[11px] text-slate-500 bg-slate-50 border border-slate-200/80 rounded-lg px-2.5 py-2 leading-snug">대화 기록은 현재 브라우저 세션에서만 보이며, 서버가 재시작되면 초기화됩니다.</p>
      <div id="historyList" class="space-y-1.5 overflow-y-auto flex-1 min-h-0 pr-1"></div>
    </div>
    <div class="pt-3 border-t border-slate-200 shrink-0">
      <button onclick="openDocsModal()" class="w-full flex items-center gap-2 text-xs font-semibold text-slate-600 hover:bg-slate-100 px-3 py-2 rounded-xl text-left">
        <span class="material-icons" style="font-size:16px;">menu_book</span>
        <span>기술 문서 보기</span>
      </button>
    </div>
  </div>

  <input id="fileInput" type="file" accept=".txt,.md" multiple class="hidden" onchange="handleFiles(this.files)"/>

  <div id="contextBar" class="hidden w-full px-4 sm:px-6 py-2 bg-teal-50/70 border-b border-teal-100 items-center gap-2 shrink-0 flex-wrap"></div>

  <main id="stream" class="w-full max-w-4xl mx-auto flex-1 min-h-0 overflow-y-auto px-4 sm:px-6 py-4 space-y-3"></main>

  <footer id="bottomInputBar" class="hidden w-full px-4 sm:px-6 py-3 bg-white border-t border-slate-200 shrink-0">
    <div class="w-full max-w-4xl mx-auto space-y-1.5">
      <div id="bottomAttBar" class="hidden flex flex-wrap gap-1.5 items-center text-xs text-slate-700"></div>
      <div class="flex items-center gap-2">
        <button onclick="document.getElementById('fileInput').click()" class="w-9 h-9 rounded-full border border-slate-200 text-slate-500 hover:text-[#008e96] hover:bg-teal-50 flex items-center justify-center shrink-0">
          <span class="material-icons" style="font-size:18px;">add</span>
        </button>
        <input id="msgInput" type="text" placeholder="예: 반도체 관련 기업들은 어떤 차이가 있어?" onkeydown="if(event.key==='Enter')sendPrompt()" class="flex-1 px-4 py-2 text-sm rounded-full border border-slate-300 bg-slate-50 focus:outline-none focus:border-[#008e96]"/>
        <button onclick="sendPrompt()" class="bg-[#008e96] hover:bg-[#00747b] text-white text-xs font-bold px-4 py-2.5 rounded-xl flex items-center gap-1.5">
          <span class="material-icons" style="font-size:15px;">send</span>
          <span>질문하기</span>
        </button>
      </div>
    </div>
  </footer>

<script>
const sessionId = 'sess-' + Math.random().toString(36).slice(2, 10);
let conversationId = null;
let context = {companyIds: [], intent: 'explore'};
let messages = [];
let pendingAttachments = [];
let attachmentNotice = '';
let isLoading = false;

function buildAttachmentChipsHtml() {
  if (!pendingAttachments.length && !attachmentNotice) return '';
  let html = '<div class="w-full flex flex-col gap-1.5 pt-1 text-left">';
  if (pendingAttachments.length) {
    html += '<div class="flex flex-wrap items-center gap-1.5">';
    pendingAttachments.forEach((a, i) => {
      const kb = Math.max(1, Math.round((a.size || 0) / 1024)) + 'KB';
      const trunc = a.truncated ? ' · 앞부분 6,000자 반영' : '';
      html += `<span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-teal-50 border border-teal-200 text-[11px] font-semibold text-slate-800">
        <span class="material-icons text-[#008e96]" style="font-size:14px;">description</span>
        <span>${a.filename} (${kb}${trunc})</span>
        <button onclick="removeAttachment(${i})" class="text-slate-400 hover:text-slate-700 ml-0.5">✕</button>
      </span>`;
    });
    html += '</div>';
    html += '<div class="text-[11px] text-slate-500">첨부 파일 내용은 답변 생성을 위해 외부 AI 모델(Groq)로 전송될 수 있으므로 민감한 개인정보는 제외해 주세요.</div>';
  }
  if (attachmentNotice) {
    html += `<div class="text-[11px] font-medium text-[#008e96]">${attachmentNotice}</div>`;
  }
  html += '</div>';
  return html;
}

function renderLanding() {
  const stream = document.getElementById('stream');
  const bottomBar = document.getElementById('bottomInputBar');
  if (bottomBar) bottomBar.classList.add('hidden');
  const quickQueries = [
    '요즘 주목받는 AI 반도체 대표주 알려줘',
    'HD현대일렉트릭 요즘 투자 매력도 어때?',
    '삼성전자와 SK하이닉스 실적을 비교해줘',
    '주식할 때 보는 PER·PBR이 뭐야?'
  ];
  stream.innerHTML = `
    <div class="w-full max-w-2xl mx-auto pt-12 sm:pt-20 pb-10 px-4 flex flex-col items-center text-center">
      <span class="material-icons text-[#14b8a6] mb-3" style="font-size:34px;">auto_awesome</span>
      <h1 class="text-2xl sm:text-[32px] font-extrabold text-slate-900 tracking-tight leading-tight mb-2.5">주식 정보, 궁금한 것부터 물어보세요</h1>
      <p class="text-sm sm:text-[15px] text-slate-500 font-medium mb-8">테마 탐색부터 기업 분석과 금융 용어까지, 질문에 맞춰 설명합니다.</p>

      <div class="w-full rounded-[22px] bg-white border-[1.5px] border-[#2dd4bf] focus-within:border-[#008e96] px-5 pt-3.5 pb-3 shadow-sm flex flex-col gap-2">
        <input id="heroInput" type="text" placeholder="예: 반도체 관련 기업들은 어떤 차이가 있어?" onkeydown="if(event.key==='Enter')sendPrompt(this.value)" class="w-full text-sm sm:text-[15px] text-slate-800 py-1.5 focus:outline-none bg-transparent"/>
        ${buildAttachmentChipsHtml()}
        <div class="w-full flex items-center justify-between pt-1">
          <button onclick="document.getElementById('fileInput').click()" class="w-8 h-8 rounded-full border border-slate-200 text-slate-400 hover:text-slate-600 hover:bg-slate-50 flex items-center justify-center">
            <span class="material-icons" style="font-size:18px;">add</span>
          </button>
          <button onclick="sendPrompt(document.getElementById('heroInput').value)" class="w-8 h-8 rounded-full bg-[#008e96] hover:bg-[#00747b] text-white shadow-sm flex items-center justify-center">
            <span class="material-icons" style="font-size:16px;">send</span>
          </button>
        </div>
      </div>

      <div class="w-full flex justify-end mt-1.5 mb-7 px-1">
        <span class="text-[11px] text-slate-400">Enter 전송 · Shift+Enter 줄바꿈</span>
      </div>

      <div class="w-full flex items-baseline gap-2 mb-3 px-0.5 text-left">
        <span class="text-xs sm:text-[13px] font-extrabold text-slate-800">이렇게 물어보세요</span>
        <span class="text-[11px] sm:text-xs text-slate-400">예시 질문을 누르면 바로 대화가 시작됩니다</span>
      </div>

      <div class="w-full grid grid-cols-1 sm:grid-cols-2 gap-3">
        ${quickQueries.map(q => `
          <div onclick="sendPrompt('${q}')" class="w-full px-5 py-4 rounded-2xl bg-white border border-slate-200/90 hover:border-[#008e96] hover:bg-teal-50/30 cursor-pointer text-left transition-all">
            <span class="text-xs sm:text-[13.5px] font-semibold text-slate-700">${q}</span>
          </div>
        `).join('')}
      </div>
    </div>`;
}

function renderStream() {
  const stream = document.getElementById('stream');
  const bottomBar = document.getElementById('bottomInputBar');
  const bottomAttBar = document.getElementById('bottomAttBar');
  if (messages.length === 0) {
    renderLanding();
    return;
  }
  if (bottomBar) bottomBar.classList.remove('hidden');
  if (bottomAttBar) {
    const chips = buildAttachmentChipsHtml();
    if (chips) {
      bottomAttBar.classList.remove('hidden');
      bottomAttBar.innerHTML = chips;
    } else {
      bottomAttBar.classList.add('hidden');
      bottomAttBar.innerHTML = '';
    }
  }
  const badgeMap = {
    general: ['금융 어시스턴트', 'bg-teal-50 text-[#008e96] border-teal-200'],
    concept: ['용어 해설', 'bg-sky-50 text-sky-700 border-sky-200'],
    broad_theme: ['사업 분야별 테마 소개', 'bg-emerald-50 text-emerald-700 border-emerald-200'],
    explore: ['테마 대표 상장주 탐색', 'bg-emerald-50 text-emerald-700 border-emerald-200'],
    analyze: ['기업 실적 · 주요 소식', 'bg-teal-50 text-[#008e96] border-teal-200'],
    compare: ['기업 실적 비교', 'bg-indigo-50 text-indigo-700 border-indigo-200'],
    evaluate: ['종합 투자 매력도 평가', 'bg-amber-50 text-amber-800 border-amber-200'],
    summary: ['핵심 요약', 'bg-purple-50 text-purple-700 border-purple-200'],
    clarify: ['분석 대상 기업 확인', 'bg-slate-100 text-slate-700 border-slate-300']
  };
  stream.innerHTML = messages.map(m => {
    if (m.role === 'user') {
      const attHtml = (m.attachments || []).map(a => `<div class="text-[11px] text-teal-100 mt-1">첨부 문서: ${a.filename || a.name}</div>`).join('');
      return `<div class="flex justify-end my-2"><div class="max-w-xl bg-[#008e96] text-white px-4 py-3 rounded-2xl rounded-tr-sm shadow-sm text-sm font-medium leading-relaxed">${m.content}${attHtml}</div></div>`;
    }
    const [bLabel, bCls] = badgeMap[m.intent] || ['AI 금융 분석', 'bg-slate-100 text-slate-700 border-slate-200'];
    const cardsHtml = (m.intent === 'explore' && (m.companies || []).length)
      ? `<div class="grid grid-cols-1 md:grid-cols-2 gap-2.5 pt-1">${m.companies.slice(0, 4).map(c => {
          const q = (m.liveQuotes || {})[c.id];
          const priceStr = q && q.currentPrice ? `실시간 시세: ${q.currentPrice}원 (${q.changeRate || '-'}) · 시총 ${q.marketCap || '-'}` : '';
          return `<div onclick="sendPrompt('${c.name} 현재 주가와 실적 분석해줘')" class="p-3.5 rounded-xl bg-slate-50 border border-slate-200 hover:border-[#008e96] cursor-pointer space-y-1">
            <div class="flex items-center justify-between"><span class="text-xs font-bold text-slate-900">${c.name} <span class="text-[10px] font-mono text-slate-400">${c.ticker || ''}</span></span><span class="text-[11px] font-bold text-[#008e96]">상세 분석 →</span></div>
            <div class="text-[11px] text-slate-700">${c.summary || c.SelectReason || ''}</div>
            ${priceStr ? `<div class="text-[11px] font-semibold text-[#008e96]">${priceStr}</div>` : ''}
          </div>`;
        }).join('')}</div>`
      : '';
    const sugsHtml = (m.suggestions || []).length
      ? `<div class="flex flex-wrap gap-1.5 pt-1">${m.suggestions.map(s => `<button onclick="sendPrompt('${s.text.replace(/'/g,"")}')" class="text-xs font-medium text-[#008e96] border border-teal-200 hover:bg-teal-50 px-3 py-1 rounded-full">${s.text}</button>`).join('')}</div>`
      : '';
    return `<div class="w-full p-4 sm:p-5 rounded-2xl bg-white border border-slate-200 my-2 space-y-3">
      <div class="flex items-center gap-2"><span class="text-[11px] font-bold px-2.5 py-0.5 rounded-md border ${bCls}">${bLabel}</span></div>
      <div class="text-sm text-slate-800 whitespace-pre-line leading-relaxed">${m.content}</div>
      ${cardsHtml}
      ${sugsHtml}
    </div>`;
  }).join('') + (isLoading ? `<div class="flex items-center gap-2.5 p-4 rounded-2xl bg-white border border-slate-200 my-2 text-xs font-medium text-slate-600">질문에 필요한 시세·재무·뉴스 자료를 확인하고 있습니다...</div>` : '');
  stream.scrollTop = stream.scrollHeight;
}

function resetHome() {
  conversationId = null;
  context = {companyIds: [], intent: 'explore'};
  messages = [];
  pendingAttachments = [];
  attachmentNotice = '';
  document.getElementById('drawer').classList.add('hidden');
  renderStream();
}

function removeAttachment(idx) {
  pendingAttachments.splice(idx, 1);
  if (!pendingAttachments.length) attachmentNotice = '';
  renderStream();
}

async function toggleDrawer() {
  const d = document.getElementById('drawer');
  d.classList.toggle('hidden');
  if (!d.classList.contains('hidden')) {
    const r = await fetch('/api/history?session_id=' + encodeURIComponent(sessionId));
    const data = await r.json();
    const list = document.getElementById('historyList');
    if (!data.items || !data.items.length) {
      list.innerHTML = '<div class="text-xs text-slate-400 py-8 text-center">저장된 대화가 없습니다.</div>';
    } else {
      list.innerHTML = data.items.map(it => `<button onclick="restoreConv('${it.id}')" class="w-full px-3 py-2.5 rounded-xl border border-slate-200/80 hover:border-teal-300 hover:bg-slate-50 flex items-center justify-between text-xs font-bold text-slate-800"><span>${it.title}</span><span class="text-[11px] font-mono text-slate-400">${it.dateLabel}</span></button>`).join('');
    }
  }
}

async function openDocsModal() {
  document.getElementById('drawer').classList.add('hidden');
  const r = await fetch('/api/docs');
  const data = await r.json();
  const titles = (data.docs || []).map(d => '• ' + d.title + ' (' + d.path + ')').join('\\n');
  messages.push({role: 'assistant', intent: 'general', content: '프로젝트 기술 문서 목록:\\n' + titles});
  renderStream();
}

async function restoreConv(cid) {
  if (isLoading) return;
  const r = await fetch('/api/restore?conversation_id=' + encodeURIComponent(cid) + '&session_id=' + encodeURIComponent(sessionId));
  if (!r.ok) return;
  const data = await r.json();
  conversationId = data.id;
  context = data.context || {companyIds: [], intent: 'explore'};
  messages = data.messages || [];
  pendingAttachments = [];
  attachmentNotice = '';
  document.getElementById('drawer').classList.add('hidden');
  renderStream();
}

async function handleFiles(files) {
  for (const f of files) {
    const lower = f.name.toLowerCase();
    if (!lower.endsWith('.txt') && !lower.endsWith('.md')) {
      attachmentNotice = `'${f.name}': 지원하지 않는 파일 형식입니다. 텍스트 문서(.txt, .md)만 첨부할 수 있습니다.`;
      continue;
    }
    if (f.size > 200 * 1024) {
      attachmentNotice = `'${f.name}': 파일 크기가 제한(최대 200KB)을 초과했습니다.`;
      continue;
    }
    const text = await f.text();
    const truncated = text.length > 6000;
    pendingAttachments.push({filename: f.name, text: text.slice(0, 6000), size: f.size, truncated});
    attachmentNotice = truncated
      ? `'${f.name}' 파일이 길어 앞부분 6,000자만 반영됩니다.`
      : `'${f.name}' 첨부됨 · 현재 질문 턴에만 사용됩니다.`;
  }
  document.getElementById('fileInput').value = '';
  renderStream();
}

async function sendPrompt(explicitText) {
  if (isLoading) return;
  const inp = document.getElementById('msgInput');
  let prompt = (explicitText !== undefined ? explicitText : (inp ? inp.value : '')).trim();
  if (!prompt && pendingAttachments.length) prompt = '첨부한 문서를 요약해줘';
  if (!prompt) return;
  if (explicitText === undefined && inp) inp.value = '';
  const atts = pendingAttachments.slice();
  const attMeta = atts.map(a => ({filename: a.filename, sizeBytes: a.size}));
  pendingAttachments = [];
  attachmentNotice = '';
  isLoading = true;
  messages.push({role: 'user', content: prompt, attachments: attMeta});
  renderStream();
  try {
    const r = await fetch('/api/chat', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({message: prompt, conversationId, context, sessionId, attachments: atts})
    });
    const data = await r.json();
    if (data.conversationId) conversationId = data.conversationId;
    if (data.context) context = data.context;
    if (data.message) messages.push(data.message);
  } finally {
    isLoading = false;
    renderStream();
  }
}
renderLanding();
</script>
</body>
</html>"""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _send_json(self, status: int, payload: object) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            if path in ("/", "/index.html"):
                body = PREVIEW_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path in ("/api/health", "/health"):
                self._send_json(200, {"status": "ok", "stack": "Python FastAPI + NiceGUI"})
                return
            if path == "/api/themes":
                self._send_json(200, {"themes": THEMES, "companies": COMPANIES})
                return
            if path == "/api/docs":
                self._send_json(200, {"docs": get_project_docs()})
                return
            if path == "/api/history":
                sid = (qs.get("session_id") or [None])[0]
                self._send_json(200, {"items": conversation_repo.list_conversations_for_session(sid)})
                return
            if path == "/api/restore":
                cid = (qs.get("conversation_id") or [""])[0]
                sid = (qs.get("session_id") or [None])[0]
                restored = conversation_repo.restore_conversation_for_session(cid, sid)
                if not restored:
                    self._send_json(404, {"detail": "대화를 찾을 수 없습니다."})
                else:
                    self._send_json(200, restored)
                return
            if path.startswith("/api/results/"):
                rid = unquote(path.split("/api/results/", 1)[1])
                sid = (qs.get("session_id") or [None])[0]
                res = analysis_result_repo.get_for_session(rid, sid) if sid else analysis_result_repo.get(rid)
                if not res:
                    self._send_json(404, {"detail": "결과를 찾을 수 없습니다."})
                else:
                    self._send_json(200, res)
                return
            if path.startswith("/api/export/"):
                rid = unquote(path.split("/api/export/", 1)[1])
                sid = (qs.get("session_id") or [None])[0]
                fmt = (qs.get("format") or ["xlsx"])[0]
                comp_id = (qs.get("company_id") or [None])[0]
                res = analysis_result_repo.get_for_session(rid, sid) if sid else analysis_result_repo.get(rid)
                if not res:
                    self._send_json(404, {"detail": "결과를 찾을 수 없습니다."})
                    return
                file_bytes, filename, media_type = export_report_excel_or_csv(
                    res, prefer_xlsx=(fmt.lower() != "csv"), company_id=comp_id
                )
                encoded_name = quote(filename)
                self.send_response(200)
                self.send_header("Content-Type", media_type)
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{encoded_name}")
                self.send_header("Content-Length", str(len(file_bytes)))
                self.end_headers()
                self.wfile.write(file_bytes)
                return
            self._send_json(404, {"detail": "Not Found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/api/chat":
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length) if length > 0 else b"{}"
                payload = json.loads(raw.decode("utf-8"))
                resp = asyncio.run(
                    process_chat_message(
                        message=str(payload.get("message") or ""),
                        conversation_id=payload.get("conversationId"),
                        client_context=payload.get("context"),
                        session_id=payload.get("sessionId"),
                        attachments=payload.get("attachments"),
                    )
                )
                if resp.get("forbidden"):
                    self._send_json(403, {"detail": resp.get("error")})
                elif resp.get("busy"):
                    self._send_json(409, {"detail": resp.get("error")})
                elif resp.get("error"):
                    self._send_json(400, {"detail": resp.get("error")})
                else:
                    self._send_json(200, resp)
                return
            self._send_json(404, {"detail": "Not Found"})

    db_manager.initialize()
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"[안내] 표준 라이브러리 프리뷰 서버가 0.0.0.0:{port} 에서 실행 중입니다.")
    server.serve_forever()


if __name__ in {"__main__", "__mp_main__"}:
    if HAS_NICEGUI:
        register_nicegui_pages()
        port = int(os.getenv("NICEGUI_PORT", os.getenv("PORT", "8080")))
        ui.run(
            title="테마주 인사이트 리서치 — Python · NiceGUI · FastAPI",
            host="0.0.0.0",
            port=port,
            reload=False,
            show=True,
        )
    else:
        preview_port = int(os.getenv("PORT", "3000"))
        _run_stdlib_preview_server(preview_port)

