"""
Global Styles & Institutional Fintech Theme Tokens for NiceGUI.
Primary Brand Color: #008e96 (Deep Teal)
"""

CUSTOM_CSS = """
<style>
  @import url('https://cdn.jsdelivr.net/gh/orioncactus/pretendard/dist/web/static/pretendard.css');
  html, body {
    height: 100dvh;
    overflow: hidden;
    overscroll-behavior: none;
  }
  :root {
    --q-primary: #008e96;
    --q-secondary: #0f766e;
    --q-accent: #14b8a6;
  }
  body, .q-page, .nicegui-content {
    font-family: 'Pretendard', -apple-system, BlinkMacSystemFont, system-ui, sans-serif !important;
    background-color: #eef3f6;
    color: #0f172a;
    margin: 0;
    padding: 0;
  }
  .brand-teal-bg {
    background-color: #008e96 !important;
  }
  .brand-teal-text {
    color: #008e96 !important;
  }
  .brand-teal-border {
    border-color: #008e96 !important;
  }
  .chat-scroll-area {
    min-height: 0 !important;
    overscroll-behavior: contain;
    -webkit-overflow-scrolling: touch;
  }
  .answer-body {
    font-size: 14.5px !important;
    line-height: 1.8 !important;
    word-break: keep-all;
    overflow-wrap: break-word;
  }
  .answer-reading {
    max-width: 72ch;
  }
  .discovery-source-btn .q-icon {
    font-size: 14px !important;
    margin-right: 4px !important;
    opacity: 0.7;
  }
  .followup-action-btn .q-icon {
    font-size: 14px !important;
    margin-right: 5px !important;
    opacity: 0.75;
  }
  .chat-scroll-area::-webkit-scrollbar,
  .canvas-scroll-body::-webkit-scrollbar {
    width: 6px;
  }
  .chat-scroll-area::-webkit-scrollbar-thumb,
  .canvas-scroll-body::-webkit-scrollbar-thumb {
    background-color: #cbd5e1;
    border-radius: 3px;
  }
  .attachment-uploader-host {
    position: fixed !important;
    left: 0 !important;
    top: 0 !important;
    width: 1px !important;
    height: 1px !important;
    margin: 0 !important;
    padding: 0 !important;
    overflow: hidden !important;
    clip: rect(0, 0, 0, 0) !important;
    clip-path: inset(50%) !important;
    white-space: nowrap !important;
    border: 0 !important;
    opacity: 0.01 !important;
  }
  .canvas-scroll-body {
    flex: 1 1 0% !important;
    min-height: 0 !important;
    overflow-y: auto !important;
    overscroll-behavior: contain !important;
    -webkit-overflow-scrolling: touch;
  }
  @media (max-width: 1023.98px) {
    .mobile-canvas-overlay {
      position: fixed !important;
      inset: 0 !important;
      top: 0 !important;
      left: 0 !important;
      width: 100vw !important;
      height: 100dvh !important;
      max-height: 100dvh !important;
      z-index: 2100 !important;
      overflow: hidden !important;
    }
  }
  @media (min-width: 1024px) {
    .mobile-canvas-overlay {
      position: static !important;
      z-index: auto !important;
      width: 520px !important;
      max-width: 48vw !important;
      height: 100% !important;
    }
  }
</style>
"""

