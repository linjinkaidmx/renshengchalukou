import hero from "../../assets/landing-original-hero.webp";
import { hideBrokenImg } from "./imgFallback";

/** Original approved illustration; only the atmosphere moves, not the artwork. */
export function LandingScene() {
  return (
    <div className="sw-scene" aria-hidden="true">
      <img className="sw-scene-art" src={hero} alt="" fetchPriority="high" decoding="async" onError={hideBrokenImg} />
      <div className="sw-scene-mist" />
      <div className="sw-stars"><i/><i/><i/><i/><i/></div>
    </div>
  );
}
