"use strict";
importScripts("./venues.js");
let adapter;
self.onmessage = async ({ data }) => {
  try {
    if (!adapter) {
      const root = new URL(data.base, self.location.href);
      if (root.origin !== self.location.origin) throw new Error("目录来源无效");
      self.atlasDataRoot = root.href;
      importScripts("./static.js");
      adapter = self.PaperAtlasStatic;
    }
    const result = await adapter.get(data.name, data.params);
    self.postMessage({ id: data.id, result });
  } catch (error) {
    self.postMessage({ id: data.id, error: String(error.message || error) });
  }
};
