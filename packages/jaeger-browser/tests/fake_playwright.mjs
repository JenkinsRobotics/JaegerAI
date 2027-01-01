// Minimal deterministic Playwright mock for jaeger-browser worker tests.
class FakePage {
  constructor(context) {
    this.context = () => context;
    this.once = () => {};
    this._url = 'about:blank';
    this._title = '';
    this._closed = false;
    this._routeHandlers = [];
    this.mouse = {
      wheel: async () => {},
    };
  }

  url() {
    return this._url;
  }

  async title() {
    return this._title;
  }

  isClosed() {
    return this._closed;
  }

  async close() {
    this._closed = true;
  }

  async route(_pattern, handler) {
    this._routeHandlers.push(handler);
  }

  async goto(targetUrl) {
    if (this._closed) throw new Error('Target page, context or browser has been closed');
    let blocked = false;
    for (const handler of this._routeHandlers) {
      await handler({
        request: () => ({ url: () => targetUrl, redirectedFrom: () => null }),
        continue: async () => {},
        abort: async (reason) => {
          blocked = true;
          throw new Error('Route aborted: ' + reason);
        },
      });
    }
    if (blocked) throw new Error('Navigation blocked');
    if (targetUrl.includes('/__simulate_disconnect')) {
      this._closed = true;
      throw new Error('Target page, context or browser has been closed');
    }
    this._url = targetUrl;
    this._title = 'Title: ' + targetUrl;
  }

  async evaluate(fn) {
    if (this._closed) throw new Error('Target page, context or browser has been closed');
    const src = String(fn);
    if (src.includes('document.body')) return 'Body text for ' + this._url;
    if (src.includes('data-jaeger-idx')) return [];
    return null;
  }

  async $$eval() {
    if (this._closed) throw new Error('Target page, context or browser has been closed');
    return [{ level: 'h1', text: 'Heading for ' + this._url }];
  }
}

export const chromium = {
  async launch() {
    return {
      async newContext() {
        return {
          on() {},
          async routeWebSocket() {},
          async route(pattern, handler) { await this.page.route(pattern, handler); },
          async close() { await this.page.close(); },
          async newPage() {
            this.page = new FakePage(this);
            return this.page;
          },
        };
      },
      async close() {},
    };
  },
};
