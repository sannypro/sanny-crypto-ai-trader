/** Production Tailwind config for the Python-served dashboard. */
module.exports = {
  content: ["./src/sanny_crypto/static/paper_dashboard.html"],
  corePlugins: { preflight: false },
  important: true,
  theme: {
    extend: {
      colors: {
        terminal: { bg: "#080d19", panel: "#111b2d", line: "#273750" },
        signal: { mint: "#56e0b0", red: "#ff8292", amber: "#f4c56c", blue: "#91b8ff" }
      },
      boxShadow: {
        terminal: "0 24px 70px rgba(0,0,0,.28)",
        mint: "0 14px 38px rgba(16,185,129,.12)"
      }
    }
  }
};
