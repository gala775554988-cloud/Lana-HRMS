import type { CapacitorConfig } from "@capacitor/cli";

/* MADAR HR iOS shell: same system, same database.
   The native app loads the live system; updates ship with the web
   deployment, no separate data copy. */
const config: CapacitorConfig = {
  appId: "app.madarhr.tanawul",
  appName: "مدار HR",
  webDir: "www",
  server: {
    url: "https://madar-hr-v2.vercel.app/?source=ios",
    cleartext: false,
  },
  ios: {
    contentInset: "always",
    backgroundColor: "#ffffff",
  },
};

export default config;
