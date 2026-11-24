/** Lightweight, responsive vector artwork. Motion is CSS-only and respects reduced motion. */
export function LandingScene() {
  return (
    <div className="sw-scene" aria-hidden="true">
      <svg viewBox="0 0 800 330" preserveAspectRatio="xMidYMid slice" xmlns="http://www.w3.org/2000/svg">
        <defs>
          <linearGradient id="sw-sky" x1="0" y1="0" x2="0" y2="1"><stop stopColor="#263e59" stopOpacity="0"/><stop offset=".58" stopColor="#557999"/><stop offset="1" stopColor="#537393"/></linearGradient>
          <linearGradient id="sw-valley" x1="0" y1="0" x2="0" y2="1"><stop stopColor="#557b9d"/><stop offset="1" stopColor="#344f70"/></linearGradient>
          <linearGradient id="sw-road" x1="0" y1="0" x2="0" y2="1"><stop stopColor="#bed1e1" stopOpacity=".45"/><stop offset="1" stopColor="#e6dfd4"/></linearGradient>
          <linearGradient id="sw-front" x1="0" y1="0" x2="0" y2="1"><stop stopColor="#2b4665"/><stop offset="1" stopColor="#1c304a"/></linearGradient>
          <radialGradient id="sw-mist"><stop stopColor="#c2d9ea" stopOpacity=".24"/><stop offset="1" stopColor="#c2d9ea" stopOpacity="0"/></radialGradient>
          <radialGradient id="sw-halo"><stop stopColor="#d3e5f5" stopOpacity=".17"/><stop offset="1" stopColor="#b3cce6" stopOpacity="0"/></radialGradient>
        </defs>
        <rect width="800" height="330" fill="url(#sw-sky)"/>
        <path fill="#476583" opacity=".68" d="M0 119L70 100 125 111 186 79 255 106 302 88 350 119 414 97 474 117 525 81 575 95 640 68 712 93 800 71V330H0Z"/>
        <path fill="#3c5877" d="M0 139Q84 131 159 99Q185 89 211 105Q266 135 326 137L397 148Q482 120 529 119Q599 112 672 93Q716 82 752 99L800 110V330H0Z"/>
        <path fill="#344f6d" d="M0 175Q112 121 221 150Q286 171 361 162Q440 132 502 153Q570 170 633 145Q716 130 800 170V330H0Z"/>
        <path fill="url(#sw-valley)" d="M0 211Q107 162 220 182Q350 220 401 203Q482 181 567 175Q709 159 800 206V330H0Z"/>
        <g className="sw-fog">
          <ellipse cx="209" cy="201" rx="230" ry="34" fill="url(#sw-mist)"/>
          <ellipse cx="581" cy="189" rx="233" ry="30" fill="url(#sw-mist)"/>
          <ellipse cx="407" cy="237" rx="177" ry="42" fill="url(#sw-mist)"/>
        </g>
        <g className="sw-paths">
          <path fill="url(#sw-road)" d="M381 281C349 255 297 237 224 217C159 200 99 195 86 182C73 168 121 154 205 149C136 160 103 173 110 179C121 191 190 196 263 212C332 228 383 242 413 281Z"/>
          <path fill="url(#sw-road)" d="M387 281C425 250 485 227 560 208C624 192 694 185 697 174C700 166 665 153 611 147C688 150 727 165 720 180C713 195 648 205 589 221C523 240 457 258 430 281Z"/>
        </g>
        <ellipse cx="402" cy="244" rx="94" ry="68" fill="url(#sw-halo)"/>
        <path fill="url(#sw-front)" d="M0 288Q97 263 191 264Q296 247 379 266Q473 247 560 267Q688 260 800 290V330H0Z"/>
        <g fill="#18293e" opacity=".75">
          <path d="M93 282l-3-16 8 14 2-19 4 18 9-14-4 19zM150 271l-8-11 12 9-2-18 6 18 9-10-4 14zM640 273l-5-18 9 14 4-19 1 19 11-10-6 15zM690 282l-6-17 11 13 3-19 3 21 10-11-4 14z"/>
        </g>
        <g transform="translate(400 262)" fill="#162738">
          <ellipse cx="0" cy="5" rx="21" ry="4" opacity=".38"/>
          <path d="M-8-29L-7-4-9 1-2 1 0-21 3 1 10 1 7-6 8-30Z"/>
          <path d="M-8-58Q-14-53-15-37L-19-20Q-5-16 0-22Q8-16 17-21L10-48Q8-56 6-58Z"/>
          <path d="M-12-52L-18-37-16-30-12-31-9-44M9-52L15-38 13-29 10-31 6-44" stroke="#142536" strokeWidth="3" strokeLinecap="round"/>
          <rect x="-9" y="-56" width="17" height="26" rx="5" fill="#30485e" stroke="#142536" strokeWidth="1.3"/>
          <path d="M-7-51Q0-54 6-51M-7-34H6" stroke="#405a71" strokeWidth="1.2" fill="none"/>
          <path d="M-7-61Q-12-67-8-73Q-3-79 4-76Q12-72 8-62L6-57H-6Z"/>
          <path d="M-8-59Q-3-56 8-59" stroke="#64778a" strokeWidth="3.5" fill="none"/>
          <path className="sw-scarf" d="M-7-59Q-16-55-26-58L-34-55-28-51Q-15-49-7-56Z" fill="#64778a"/>
        </g>
      </svg>
    </div>
  );
}
