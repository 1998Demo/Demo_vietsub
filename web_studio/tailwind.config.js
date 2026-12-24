/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      colors: {
        d98: {
          bg: "#08080A",
          surface: "#111115",
          card: "#17171D",
          border: "#2A2A34",
          red: "#FF0033",
          redHover: "#FF2A55",
          cyan: "#22D3EE",
          text: "#F5F5F7",
          muted: "#A1A1AA",
        },
      },
    },
  },
  plugins: [],
};
