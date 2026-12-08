(() => {
  "use strict";
  const aliases = new Map(
    Object.entries({
      TPAMI: "IEEE-TPAMI",
      "IEEE TPAMI": "IEEE-TPAMI",
      "IEEE TNNLS": "IEEE-TNNLS",
      "IEEE T-RO": "IEEE-TRO",
      "IEEE T-ASE": "IEEE-TASE",
      "T-RO": "IEEE-TRO",
      TRO: "IEEE-TRO",
      "RA-L": "IEEE-RAL",
      "IEEE RA-L": "IEEE-RAL",
      PACMSE: "ACM-PACMSE",
      TIP: "IEEE-TIP",
      TGRS: "IEEE-TGRS",
      TII: "IEEE-TII",
      TIFS: "IEEE-TIFS",
      GRL: "AGU-GRL",
      TKDE: "IEEE-TKDE",
      "IEEE TKDE": "IEEE-TKDE",
    }),
  );
  const meetings = new Set([
    "AAAI",
    "ACL",
    "ACM MM",
    "AISTATS",
    "CVPR",
    "CoRL",
    "ECCV",
    "EMNLP",
    "Findings of ACL",
    "Findings of EMNLP",
    "ICCV",
    "ICLR",
    "ICML",
    "ICRA",
    "IJCAI",
    "IROS",
    "KDD",
    "NeurIPS",
    "RSS",
    "UAI",
  ]);
  const others = new Set(["arXiv", "预印本", "出处待核"]);
  const label = (value) => aliases.get(value) || value || "";
  const kind = (value) => (others.has(value) ? "other" : meetings.has(value) ? "conference" : "journal");
  globalThis.AtlasVenues = { label, kind, matches: (value, type) => !type || kind(value) === type };
})();
