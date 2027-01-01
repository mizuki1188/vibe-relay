// Без консольного окна рядом с приложением на Windows.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    vibe_relay_lib::run();
}
