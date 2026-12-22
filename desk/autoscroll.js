// Keep every chat view pinned to the newest message (Operator, 2026-12-20:
// replies arrived off-screen and the composer had to be hunted for).
(() => {
  const SEL = ".messages,.con-log,#librarianMessages,#chatMessages,#libWorkshopLog,.chat-messages";
  function pin(el){
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    if (nearBottom) el.scrollTop = el.scrollHeight;
  }
  const mo = new MutationObserver(muts => {
    for (const m of muts) {
      const el = m.target.nodeType === 1 ? m.target : m.target.parentElement;
      if (el && el.matches && el.matches(SEL)) pin(el);
    }
  });
  function watch(){ document.querySelectorAll(SEL).forEach(el => mo.observe(el, {childList:true, subtree:true})); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", watch); else watch();
})();
