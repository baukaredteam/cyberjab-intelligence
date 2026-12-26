import js from "@eslint/js";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist", "src/api/generated.ts", "src/components/ui", "src/components/uistacks"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
);
