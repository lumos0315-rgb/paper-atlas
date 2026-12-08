(() => {
  "use strict";
  function entries() {
    try {
      const rows = JSON.parse(localStorage.getItem("paper-atlas.accepted-ideas.v1") || "[]");
      return Array.isArray(rows)
        ? rows.filter(
            (r) =>
              r &&
              /^[a-f0-9]{32}$/.test(r.id) &&
              typeof r.receipt === "string" &&
              typeof r.server === "string",
          )
        : [];
    } catch {
      return [];
    }
  }
  async function read(record) {
    const cfg = await (
      await fetch("./ideas-config.json", { cache: "no-store", credentials: "omit" })
    ).json();
    if (!cfg.endpoint) throw new Error("旧版服务尚未连接，本机凭据已保留");
    const target = new URL(cfg.endpoint, document.baseURI);
    const local =
      ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname) &&
      target.hostname === location.hostname;
    if (
      (target.protocol !== "https:" && !local) ||
      target.username ||
      target.password ||
      target.search ||
      target.hash
    )
      throw Error("旧版地址无法核验");
    const base = target.href.replace(/[/]+$/, ""),
      pub = cfg.publicKey;
    const opts = {
      credentials: "omit",
      cache: "no-store",
      redirect: "error",
      referrerPolicy: "no-referrer",
      signal: AbortSignal.timeout(9000),
    };
    if (pub) {
      if (
        pub.kty !== "EC" ||
        pub.crv !== "P-256" ||
        pub.d ||
        record.server !== "P-256:" + pub.x + "." + pub.y
      )
        throw Error("旧版研究服务身份不符");
      const challenge = crypto.randomUUID().replaceAll("-", ""),
        r = await fetch(base + "/api/ideas/health?nonce=" + challenge, opts);
      if (!r.ok) throw Error("旧研究服务暂不可达，本机凭据已保留");
      const v = await r.json(),
        key = await crypto.subtle.importKey("jwk", pub, { name: "ECDSA", namedCurve: "P-256" }, false, [
          "verify",
        ]);
      const signature = Uint8Array.from(
        atob(
          String(v.signature || "")
            .replaceAll("-", "+")
            .replaceAll("_", "/"),
        ),
        (c) => c.charCodeAt(0),
      );
      if (
        v.nonce !== challenge ||
        !(await crypto.subtle.verify(
          { name: "ECDSA", hash: "SHA-256" },
          key,
          signature,
          new TextEncoder().encode(challenge),
        ))
      )
        throw Error("旧版服务签名未通过核验");
    } else if (!local || record.server !== base) throw Error("旧版服务身份未核实");
    const r = await fetch(base + "/api/ideas/jobs/" + record.id, {
      ...opts,
      signal: AbortSignal.timeout(10000),
      headers: { Authorization: "Bearer " + record.receipt },
    });
    if (!r.ok) throw Error("旧版材料暂未取回，本机凭据已保留");
    const v = await r.json();
    if (v.id !== record.id) throw Error("旧任务身份未核实");
    const text = v.partial_report || v.report || "";
    const partial =
      Boolean(v.partial_report) ||
      v.status !== "done" ||
      (v.report_kind === "evidence_limited" && /任务停在|等待恢复|研究任务未完成/.test(text));
    return { label: partial ? "旧版阶段材料" : "旧版已完成报告", stage: v.stage || v.status, text };
  }
  window.AtlasLegacy = { entries, read };
})();
