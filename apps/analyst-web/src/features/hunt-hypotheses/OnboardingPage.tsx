import { FieldOnboardingPanel } from "../customers/FieldOnboardingPanel";
import { HuntLogOnboardingPanel } from "./HuntLogOnboardingPanel";

/**
 * The onboarding route hosts the M10 hunt log sheet first and keeps the
 * existing M7-B field onboarding sheet reachable below it.
 */
export function OnboardingPage() {
  return (
    <div className="onboarding-sheets">
      <HuntLogOnboardingPanel />
      <FieldOnboardingPanel />
    </div>
  );
}
