import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach } from "vitest";

// jsdom не умеет размеры, прокрутку и модальные окна.
class NoResize implements ResizeObserver {
  constructor(private readonly report: ResizeObserverCallback) {}
  observe(target: Element): void {
    this.report([{ target, contentRect: { width: 600, height: 200 } } as unknown as ResizeObserverEntry], this);
  }
  unobserve(): void {
    /* наблюдать нечего */
  }
  disconnect(): void {
    /* наблюдать нечего */
  }
}
globalThis.ResizeObserver = NoResize;
Element.prototype.scrollIntoView = () => undefined;
HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
  this.open = true;
};
HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
  this.open = false;
  this.dispatchEvent(new Event("close"));
};

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  location.hash = "#/";
});
afterEach(cleanup);
