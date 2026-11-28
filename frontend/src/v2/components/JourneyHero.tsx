import { LandingScene } from "./LandingScene";

function JourneyTitle() {
  return (
    <div className="sw-title-group">
      <div className="sw-edition"><span>互动叙事体验</span></div>
      <h1 id="sw-title">人生岔路口</h1>
      <svg className="sw-brushline" aria-hidden="true" viewBox="0 0 340 16">
        <path d="M1 13C57-2 99 0 164 8c64 8 124 11 175-7-44 21-105 19-177 11C93 3 56 3 1 13Z" fill="currentColor" />
      </svg>
    </div>
  );
}

function JourneyIntroduction() {
  return (
    <div className="sw-introduction">
      <p className="sw-lead">如果人生有另一条路，你会怎么选？</p>
      <p className="sw-subtitle">跟随真实故事，走进别人的命运。<br />每一次选择，都会把你带向不同的人生。</p>
    </div>
  );
}

function StartJourneyButton({ onStart }: { onStart: () => void }) {
  return (
    <div className="sw-action">
      <button type="button" className="sw-start" onClick={onStart}>
        开始体验 <span aria-hidden="true">→</span>
      </button>
    </div>
  );
}

export function JourneyHero({ onStart }: { onStart: () => void }) {
  return (
    <section className="sw-hero" aria-labelledby="sw-title">
      <LandingScene />
      <div className="sw-width sw-hero-inner">
        <div className="sw-hero-copy">
          <JourneyTitle />
          <JourneyIntroduction />
          <StartJourneyButton onStart={onStart} />
        </div>
      </div>
    </section>
  );
}
