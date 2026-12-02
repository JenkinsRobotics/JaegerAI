/** Optional native chrome; browser windows use the same HTTP-backed surfaces. */
type Desktop = {
  open_page?: (page: string) => Promise<void>;
  open_floating?: () => Promise<void>;
  hide_floating?: () => Promise<void>;
  resize_floating?: (height: number) => Promise<void>;
};
export const desktop = () =>
  (window as unknown as { pywebview?: { api?: Desktop } }).pywebview?.api;
export const menuBridge = () =>
  (
    window as unknown as {
      webkit?: {
        messageHandlers?: {
          jaeger?: { postMessage: (value: unknown) => void };
        };
      };
    }
  ).webkit?.messageHandlers?.jaeger;

export async function openPage(page: string) {
  if (menuBridge()) menuBridge()!.postMessage({ page });
  else if (desktop()?.open_page) await desktop()!.open_page!(page);
  else
    window.open(
      page === "rich-tui" ? "/?surface=tui" : `/#${page}`,
      "jaeger-agent",
    );
}
export async function openFloating() {
  if (menuBridge()) menuBridge()!.postMessage({ action: "floating_input" });
  else if (desktop()?.open_floating) await desktop()!.open_floating!();
  else
    window.open(
      "/?surface=floating",
      "jaeger-floating-input",
      "popup,width=720,height=180",
    );
}
export async function hideFloating() {
  window.dispatchEvent(new Event("jaeger-floating-hide"));
  if (desktop()?.hide_floating) await desktop()!.hide_floating!();
  else window.close();
}
