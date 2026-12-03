import { main, failureText } from "./node_modules/universal-parcel-scraper/dist/cli/index.js";

try {
  const port = String(process.env.PORT || "8080");
  await main(["serve", "--host", "0.0.0.0", "--port", port]);
} catch (error) {
  console.error(failureText(error));
  process.exitCode = 1;
}
