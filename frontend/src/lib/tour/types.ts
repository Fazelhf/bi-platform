/**
 * Guided tour («راهنما») — the robot walks the user through a page, one part
 * at a time, with everything else blurred.
 *
 * A step points at the page by CSS selector, almost always a
 * `[data-tour="…"]` attribute put on the element for this purpose, so a
 * restyle (classes change) does not break the tour. A step whose element is
 * not on the page right now — a section hidden for this role, a chart with
 * no data — is simply skipped.
 */

export type Placement = "auto" | "top" | "bottom" | "left" | "right";

export interface TourStep {
  /** The element to spotlight. None → the robot speaks in the middle. */
  target?: string;
  /**
   * One step per matching (visible) element, e.g. every chart on the page.
   * `title`/`body` may then be functions of the element.
   */
  each?: string;
  title: string | ((el: HTMLElement) => string);
  body: string | ((el: HTMLElement) => string);
  placement?: Placement;
  /** Robot mood for this step (only changes the animation). */
  mood?: "wave" | "talk" | "point" | "happy";
  /** Show this step only when something matching this is on the page. */
  requires?: string;
  /**
   * A question with two answers instead of «بعدی». «yes» runs `onYes` (e.g.
   * switch the page to its daily view), waits for the page, then shows
   * `then` before carrying on; «no» skips straight past them.
   */
  choice?: {
    yes: string;
    no: string;
    onYes?: () => void;
    then: TourStep[];
  };
}

export interface Tour {
  /** Stable id; «seen» is remembered per id. */
  id: string;
  /** Shown on the help button's hover and the first bubble. */
  title: string;
  steps: TourStep[];
}

/** A step resolved against the live page. */
export interface ResolvedStep {
  el: HTMLElement | null;
  title: string;
  body: string;
  placement: Placement;
  mood: NonNullable<TourStep["mood"]>;
  choice?: TourStep["choice"];
}
