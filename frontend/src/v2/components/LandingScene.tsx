import landscape from "../../assets/journey/landscape.webp";
import portrait from "../../assets/journey/portrait.webp";

export function LandingScene() {
  return (
    <picture className="sw-scene" aria-hidden="true">
      <source media="(max-width: 700px)" srcSet={portrait} width="941" height="1672" />
      <img src={landscape} alt="" width="1672" height="941" fetchPriority="high" />
    </picture>
  );
}
