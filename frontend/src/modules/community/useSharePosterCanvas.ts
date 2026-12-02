import { useEffect, useState } from "react";
import { renderSharePoster, type SharePosterRenderInput } from "./sharePosterRenderer";

interface PosterFrame {
  canvas: HTMLCanvasElement;
  input: SharePosterRenderInput;
  painted: boolean;
}

export function useSharePosterCanvas(
  canvas: HTMLCanvasElement | null,
  input: SharePosterRenderInput | null,
) {
  const [frame, setFrame] = useState<PosterFrame | null>(null);

  useEffect(() => {
    if (!canvas || !input) return;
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
  const visible = displayed && input && (!displayed.input.shareUrl || displayed.input.shareUrl === input.shareUrl)
    ? displayed
    : null;
  return {
    presentable: visible !== null,
    painted: visible?.painted === true,
    ready: displayed?.input === input,
  };
}
