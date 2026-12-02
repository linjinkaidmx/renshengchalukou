import { useEffect, useState } from "react";
import { renderSharePoster, type SharePosterRenderInput } from "./sharePosterRenderer";

interface PosterFrame {
  canvas: HTMLCanvasElement;
  input: SharePosterRenderInput;
  painted: boolean;
}

export function useSharePosterCanvas(
  canvas: HTMLCanvasElement | null,
  input: SharePosterRenderInput,
) {
  const [frame, setFrame] = useState<PosterFrame | null>(null);

  useEffect(() => {
    if (!canvas) return;
    const controller = new AbortController();
    const finish = (painted: boolean) => {
      if (!controller.signal.aborted) {
        setFrame({ canvas, input, painted });
      }
    };
    void renderSharePoster(canvas, input, controller.signal).then(finish, () => finish(false));
    return () => controller.abort();
  }, [canvas, input]);

  const displayed = frame?.canvas === canvas ? frame : null;
  return {
    presentable: displayed !== null,
    painted: displayed?.painted === true,
    ready: displayed?.input === input,
  };
}
