"""
Global Styles & Institutional Fintech Theme Tokens for NiceGUI.
Primary Brand Color: #008e96 (Deep Teal)
"""

CUSTOM_CSS = """
<style>
  @import url('https://cdn.jsdelivr.net/gh/orioncactus/pretendard/dist/web/static/pretendard.css');
  body, .q-page, .nicegui-content {
    font-family: 'Pretendard', -apple-system, BlinkMacSystemFont, system-ui, sans-serif !important;
    background-color: #f8fafc;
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
  .chat-scroll-area::-webkit-scrollbar {
    width: 6px;
  }
  .chat-scroll-area::-webkit-scrollbar-thumb {
    background-color: #cbd5e1;
    border-radius: 3px;
  }
</style>
"""
