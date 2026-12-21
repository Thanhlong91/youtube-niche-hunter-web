// Cross-tab handoff values (e.g. Trend Hunter row menu → X-Ray / Saturation,
// homepage recent work → Outlier history / Trend dialogs). The source writes
// here and switches tab; the target consumes and clears the value on render.

export const handoff = {
  xrayTarget: null,
  saturationTarget: null,
  outlierScanId: null,
  trendHistory: false,
  trendCookie: false,
};
