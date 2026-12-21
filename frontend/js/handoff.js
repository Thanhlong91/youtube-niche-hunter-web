// Cross-tab handoff values (e.g. Trend Hunter row menu → X-Ray / Saturation).
// The source view writes here and switches tab; the target view consumes and
// clears the value when it renders.

export const handoff = {
  xrayTarget: null,
  saturationTarget: null,
};
