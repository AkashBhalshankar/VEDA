export const LOOKS = ["robot", "aurora"];

/** A robot face: a round metal head with a dark visor, two glowing eyes, ear lights, an antenna and a mouth. */
function RobotFace() {
  return (
    <svg viewBox="0 0 100 100" width="100%" height="100%" className="robot-svg">
      <defs>
        <radialGradient id="robot-metal" cx="35%" cy="28%" r="85%">
          <stop offset="0%" stopColor="#3b4a63" /><stop offset="55%" stopColor="#141c2b" /><stop offset="100%" stopColor="#070b13" />
        </radialGradient>
        <linearGradient id="robot-visor" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#0b1626" /><stop offset="100%" stopColor="#02060d" />
        </linearGradient>
      </defs>
      <g className="robot-antenna"><line x1="50" y1="4" x2="50" y2="-5" /><circle cx="50" cy="-8" r="3.2" /></g>
      <circle cx="50" cy="50" r="47" className="robot-head" fill="url(#robot-metal)" />
      <circle cx="50" cy="50" r="47" className="robot-rim" />
      <path d="M 18 28 A 40 40 0 0 1 60 11" className="robot-shine" />
      <circle cx="6" cy="52" r="3.6" className="robot-ear" /><circle cx="94" cy="52" r="3.6" className="robot-ear" />
      <rect x="15" y="30" width="70" height="38" rx="19" className="robot-visor" fill="url(#robot-visor)" />
      <g className="robot-eyes">
        <rect className="robot-eye" x="29" y="39" width="14" height="20" rx="7" />
        <rect className="robot-eye" x="57" y="39" width="14" height="20" rx="7" />
      </g>
      <line x1="42" y1="78" x2="58" y2="78" className="robot-smile" />
      <g className="robot-mouth">
        {[0, 1, 2, 3, 4].map((i) => <rect key={i} className="robot-bar" x={38 + i * 5} y="73" width="3" height="10" rx="1.5" style={{ animationDelay: `${-i * 0.09}s` }} />)}
      </g>
    </svg>
  );
}

/** A soft fluid sphere of light: the other look. */
function AuroraBlob() {
  return (
    <div className="aurora" aria-hidden="true">
      <span className="aurora-a" /><span className="aurora-b" /><span className="aurora-c" /><span className="aurora-glass" />
    </div>
  );
}

/**
 * The orb. Drawn with CSS and SVG, never an image, so it follows the accent colour and reacts to the voice state:
 * idle breathes and blinks, listening opens its eyes wide with a ripple, thinking looks around, speaking moves its mouth,
 * and muted means asleep: closed eyes and floating z z z.
 */
export default function RoboOrb({ state = "idle", size = 96, look = "robot" }) {
  return (
    <div className="robo" data-state={state} data-look={look} style={{ width: size, height: size }} aria-hidden="true">
      <span className="robo-ripple" /><span className="robo-ripple" style={{ animationDelay: "-.9s" }} />
      {look === "aurora" ? <AuroraBlob /> : <RobotFace />}
      {state === "muted" && <span className="robo-zzz" data-testid="sleeping"><i>z</i><i>z</i><i>z</i></span>}
    </div>
  );
}
