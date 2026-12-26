// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0

//! Opens a real terminal for steps that need you, such as signing in. The page
//! picks from fixed choices and can't send a command of its own.

use std::process::Command;

use crate::engine::program;

/// The harness arguments for a step, or why it isn't allowed.
fn arguments(step: &str, kind: &str, url: Option<&str>) -> Result<Vec<String>, String> {
    let fine = match step {
        "sign-in" => matches!(kind, "claude" | "codex" | "agy") && url.is_none(),
        "box" => matches!(kind, "claude" | "codex" | "agy" | "local") && (kind == "local") == url.is_some(),
        _ => false,
    };
    if !fine || !url.is_none_or(local_address) {
        return Err("That isn't something the app can open.".into());
    }
    let mut out = vec![step.to_string(), kind.to_string()];
    if let Some(url) = url {
        out.extend(["--url".into(), url.into()]);
    }
    Ok(out)
}

/// Only a model server on this computer: http://127.0.0.1:PORT or http://localhost:PORT.
fn local_address(url: &str) -> bool {
    ["http://127.0.0.1:", "http://localhost:"]
        .iter()
        .find_map(|start| url.strip_prefix(start))
        .is_some_and(|port| (2..=5).contains(&port.len()) && port.bytes().all(|b| b.is_ascii_digit()))
}

#[cfg(windows)]
pub fn open(step: &str, kind: &str, url: Option<&str>) -> Result<(), String> {
    use std::os::windows::process::CommandExt;
    let arguments = arguments(step, kind, url)?.join(" ");
    let program = program()?.display().to_string().replace('\'', "''");
    Command::new("powershell.exe")
        .args(["-NoLogo", "-NoProfile", "-NoExit", "-Command", &format!("& '{program}' {arguments}")])
        .creation_flags(0x0000_0010) // a console of its own
        .spawn()
        .map(|_| ())
        .map_err(|_| "A terminal couldn't be opened.".into())
}

#[cfg(not(windows))]
pub fn open(step: &str, kind: &str, url: Option<&str>) -> Result<(), String> {
    let arguments = arguments(step, kind, url)?.join(" ");
    _ = (Command::new("true"), program()?);
    Err(format!("Run this in a terminal: harness {arguments}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_fixed_steps_are_allowed() {
        assert_eq!(arguments("sign-in", "agy", None).unwrap(), ["sign-in", "agy"]);
        assert_eq!(
            arguments("box", "local", Some("http://127.0.0.1:8084")).unwrap(),
            ["box", "local", "--url", "http://127.0.0.1:8084"]
        );
        for (step, kind, url) in [
            ("run", "claude", None),
            ("sign-in", "local", None),
            ("sign-in", "claude; calc", None),
            ("box", "local", None),
            ("box", "claude", Some("http://127.0.0.1:80")),
            ("box", "local", Some("http://127.0.0.1:80; calc")),
            ("box", "local", Some("http://example.com:80")),
            ("box", "local", Some("http://127.0.0.1:")),
        ] {
            assert!(arguments(step, kind, url).is_err(), "{step} {kind} {url:?}");
        }
    }
}
