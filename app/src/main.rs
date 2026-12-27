// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0

//! The desktop window for ezhx.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod console;
mod engine;
mod notice;

use engine::Engine;
use tauri::{AppHandle, Manager, RunEvent, State};

/// Called once the page is listening, so it can't miss the first news.
#[tauri::command]
fn engine_start(app: AppHandle, engine: State<'_, Engine>) -> Result<(), String> {
    engine.start(app)
}

#[tauri::command]
fn engine_send(line: &str, engine: State<'_, Engine>) -> Result<(), String> {
    engine.send(line)
}

/// Open a terminal for the steps you do yourself: setting up a box and signing in.
#[tauri::command]
fn open_console(step: &str, kind: &str) -> Result<(), String> {
    console::open(step, kind)
}

#[tauri::command]
fn open_pull(url: &str) -> Result<(), String> {
    console::open_pull(url)
}

#[tauri::command]
fn open_link(url: &str) -> Result<(), String> {
    console::open_link(url)
}

/// Say that an agent is done or needs you, when you're looking at something else.
#[tauri::command]
fn notify(app: AppHandle, title: &str, body: &str, about: String) -> Result<(), String> {
    notice::show(app, title, body, about)
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(Engine::default())
        .invoke_handler(tauri::generate_handler![
            engine_start,
            engine_send,
            open_console,
            open_pull,
            open_link,
            notify
        ])
        .build(tauri::generate_context!())
        .expect("the window couldn't open")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                app.state::<Engine>().close();
            }
        });
}
