/** Recheck the session when returning from another tab or the browser's history cache. */
export function onAccountPageResume(refresh: () => void) {
  const onVisible = () => { if (!document.hidden) refresh(); };
  const onPageShow = (event: PageTransitionEvent) => { if (event.persisted) refresh(); };
  document.addEventListener("visibilitychange", onVisible);
  window.addEventListener("pageshow", onPageShow);
  return () => {
    document.removeEventListener("visibilitychange", onVisible);
    window.removeEventListener("pageshow", onPageShow);
  };
}
