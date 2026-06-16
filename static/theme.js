/**
 * DeBOOKS Theme Management System
 * Handles dark/light mode switching with localStorage persistence
 */

(function () {
  "use strict";

  const STORAGE_KEY = "debooks-theme";
  const THEME_DARK = "dark";
  const THEME_LIGHT = "light";

  /**
   * Initialize theme on page load
   */
  function initializeTheme() {
    const savedTheme = localStorage.getItem(STORAGE_KEY);
    let theme = savedTheme;

    // If no saved preference, use system preference
    if (!theme) {
      theme = window.matchMedia("(prefers-color-scheme: dark)").matches
        ? THEME_DARK
        : THEME_LIGHT;
    }

    applyTheme(theme);
  }

  /**
   * Apply theme to the document
   */
  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    updateThemeIcon(theme);
    localStorage.setItem(STORAGE_KEY, theme);
  }

  /**
   * Update theme toggle button icon
   */
  function updateThemeIcon(theme) {
    const buttons = document.querySelectorAll(
      "#theme-toggle-btn, .theme-toggle-btn",
    );
    buttons.forEach((btn) => {
      if (theme === THEME_DARK) {
        btn.innerHTML = '<i class="fas fa-moon"></i>';
        btn.setAttribute("title", "Switch to Light Mode");
        btn.setAttribute("aria-label", "Switch to Light Mode");
      } else {
        btn.innerHTML = '<i class="fas fa-sun"></i>';
        btn.setAttribute("title", "Switch to Dark Mode");
        btn.setAttribute("aria-label", "Switch to Dark Mode");
      }
    });
  }

  /**
   * Toggle theme
   */
  function toggleTheme() {
    const currentTheme = document.documentElement.getAttribute("data-theme");
    const newTheme = currentTheme === THEME_DARK ? THEME_LIGHT : THEME_DARK;
    applyTheme(newTheme);
  }

  /**
   * Setup theme toggle button handlers
   */
  function setupThemeToggle() {
    const buttons = document.querySelectorAll(
      "#theme-toggle-btn, .theme-toggle-btn",
    );
    buttons.forEach((btn) => {
      btn.addEventListener("click", toggleTheme);
    });
  }

  /**
   * Listen for system theme preference changes
   */
  function setupSystemThemeListener() {
    if (window.matchMedia) {
      window
        .matchMedia("(prefers-color-scheme: dark)")
        .addEventListener("change", (e) => {
          // Only apply if no user preference is saved
          if (!localStorage.getItem(STORAGE_KEY)) {
            applyTheme(e.matches ? THEME_DARK : THEME_LIGHT);
          }
        });
    }
  }

  /**
   * Initialize on DOM ready
   */
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => {
      initializeTheme();
      setupThemeToggle();
      setupSystemThemeListener();
    });
  } else {
    initializeTheme();
    setupThemeToggle();
    setupSystemThemeListener();
  }

  // Expose theme functions globally for debugging/admin purposes
  window.debooks = window.debooks || {};
  window.debooks.theme = {
    toggle: toggleTheme,
    set: applyTheme,
    get: () => document.documentElement.getAttribute("data-theme"),
  };
})();
