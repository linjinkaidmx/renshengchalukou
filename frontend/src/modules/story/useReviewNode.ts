import { useSearchParams } from "react-router-dom";

/** Archive links and the reader's history controls open the same read-only view. */
export function useReviewNode() {
  const [params, setParams] = useSearchParams();
  const node = params.get("review");
  const select = (nodeId: string | null) => {
    if (node === nodeId) return;
    const next = new URLSearchParams(params);
    if (nodeId) next.set("review", nodeId);
    else next.delete("review");
    setParams(next, { replace: true, preventScrollReset: true });
  };
  return [node, select] as const;
}
