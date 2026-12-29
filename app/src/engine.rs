// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0

//! Starts the harness engine and passes messages between it and the page.
//! Every rule about what an agent may do lives in the engine, not here.

use std::env;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};

use tauri::{AppHandle, Emitter};

/// How long the engine gets to stop its agents and boxes when the window closes.
const CLOSING: Duration = Duration::from_secs(40);
/// The longest message the page may send: a prompt with five images of 5 MB fits.
const LONGEST: usize = 40_000_000;

#[derive(Default)]
pub struct Engine {
    input: Mutex<Option<ChildStdin>>,
    child: Mutex<Option<Child>>,
}

/// The installed harness command: EZHX_ENGINE, or the one in the harness's own folder.
pub fn program() -> Result<PathBuf, String> {
    let path = match env::var_os("EZHX_ENGINE") {
        Some(chosen) => PathBuf::from(chosen),
        None => {
            let home = env::var_os("EZHX_HOME")
                .map(PathBuf::from)
                .or_else(|| env::home_dir().map(|home| home.join(".ezhx")))
                .ok_or("Your home folder couldn't be found.")?;
            home.join("app").join(if cfg!(windows) { "Scripts/ezhx.exe" } else { "bin/ezhx" })
        }
    };
    if path.is_absolute() && path.is_file() {
        Ok(path)
    } else {
        Err(format!("The harness engine isn't installed at {}.", path.display()))
    }
}

fn hidden(command: &mut Command) -> &mut Command {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000); // no console window
    }
    command
}

impl Engine {
    /// Start the engine. Each line it says goes to the page as an "engine" event.
    pub fn start(&self, app: AppHandle) -> Result<(), String> {
        let mut child_slot = self.child.lock().unwrap();
        if let Some(child) = child_slot.as_mut() {
            if matches!(child.try_wait(), Ok(None)) {
                return Ok(()); // the page was only reloaded
            }
            *child_slot = None;
            *self.input.lock().unwrap() = None;
        }
        let mut child = hidden(Command::new(program()?).arg("connect"))
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .spawn()
            .map_err(|error| format!("The harness engine couldn't start ({error})."))?;
        *self.input.lock().unwrap() = child.stdin.take();
        let output = child.stdout.take().ok_or("The harness engine has no output.")?;
        *child_slot = Some(child);
        thread::spawn(move || {
            for line in BufReader::new(output).lines() {
                match line {
                    Ok(line) => _ = app.emit("engine", line),
                    Err(_) => break,
                }
            }
            _ = app.emit("engine-closed", ());
        });
        Ok(())
    }

    pub fn send(&self, line: &str) -> Result<(), String> {
        if line.len() > LONGEST || line.contains('\n') {
            return Err("That message is too long.".into());
        }
        let mut input = self.input.lock().unwrap();
        let pipe = input.as_mut().ok_or("The harness engine isn't running.")?;
        writeln!(pipe, "{line}")
            .and_then(|()| pipe.flush())
            .map_err(|_| "The harness engine has stopped.".into())
    }

    /// Close the pipe, which makes the engine stop every run, and wait for it to finish.
    pub fn close(&self) {
        drop(self.input.lock().unwrap().take());
        if let Some(mut child) = self.child.lock().unwrap().take() {
            let start = Instant::now();
            while start.elapsed() < CLOSING {
                if !matches!(child.try_wait(), Ok(None)) {
                    return;
                }
                thread::sleep(Duration::from_millis(50));
            }
            _ = child.kill();
        }
    }
}
