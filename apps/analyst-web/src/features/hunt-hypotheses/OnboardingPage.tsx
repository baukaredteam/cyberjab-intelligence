import { FieldOnboardingPanel } from "../customers/FieldOnboardingPanel";
import { HuntLogOnboardingPanel } from "./HuntLogOnboardingPanel";

/** Hosts the hunt log sheet above the existing field onboarding sheet. */
export function OnboardingPage() {
  return (
    <div className="onboarding-sheets">
      <HuntLogOnboardingPanel />
      <FieldOnboardingPanel />
    </div>
  );
}
