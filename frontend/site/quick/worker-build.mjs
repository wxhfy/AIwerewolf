// Minify only internal Table methods and transient reasoning fields. Keep messages,
// saved moves, replay projections and dynamically indexed line/profile keys intact.
// parity.mjs uses the same bundle settings to catch accidental wire renames.
export const workerBuild = {
    charset: "utf8",
    bundle: true,
    minify: true,
    platform: "browser",
    mangleProps: /^(state|player|emit|select|visible|speak|kill|finish|snapshot|discussionTurn|exchange|aftermath|election|campaignChecks|grievance|previous|position|voice|calls|remember|bias|accusers|witnesses|pressure|suspects|stated|pointed|personality|promised|checks|spoken)$/,
};
