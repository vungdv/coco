// In-page login QR reader for chat.zalo.me (preorder 2.design-headless-login.md §3). Read-only: it never clicks.
//
// `reader.py` wraps this file like reader.js and passes it to `playwright-cli --raw eval`. Every selector is in `SEL`.
//
// Output (both keys always present):
//   qr        the QR code as a "data:image/png;base64,..." URL, or null when the page shows none or it cannot be read
//   expired   true when Zalo shows that the code ran out (SEL.login_qr_expired is on the page)

function readLoginQr(SEL) {
  const result = { qr: null, expired: false };
  const visible = (el) => !!el && (el.offsetWidth > 0 || el.offsetHeight > 0 || el.getClientRects().length > 0);
  result.expired = !!SEL.login_qr_expired && visible(document.querySelector(SEL.login_qr_expired));

  const el = document.querySelector(SEL.login_qr);
  if (!el) return result;
  const png = (c) => {
    const url = c.toDataURL("image/png");
    return url.startsWith("data:image/png;base64,") && url.length > 100 ? url : null;
  };
  if (el instanceof HTMLCanvasElement) {
    result.qr = png(el);
  } else if (el instanceof HTMLImageElement) {
    if (el.src.startsWith("data:image/png;base64,")) {
      result.qr = el.src;
    } else if (el.complete && el.naturalWidth > 0) {
      const c = document.createElement("canvas");
      c.width = el.naturalWidth;
      c.height = el.naturalHeight;
      c.getContext("2d").drawImage(el, 0, 0);
      result.qr = png(c); // throws when the picture is cross-origin; the caller reports it as unreadable
    }
  } else {
    const inner = el.querySelector("canvas");
    if (inner) result.qr = png(inner);
  }
  return result;
}
