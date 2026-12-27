// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0

//! Opens a real terminal for steps that need you, such as signing in. The page
//! picks from fixed choices and can't send a command of its own.

use std::process::Command;

use crate::engine::program;

/// The harness arguments for a step, or why it isn't allowed.
fn arguments(step: &str, kind: &str) -> Result<[String; 2], String> {
    if step != "sign-in" || !matches!(kind, "claude" | "codex" | "agy") {
        return Err("That isn't something the app can open.".into());
    }
    Ok([step.into(), kind.into()])
}

#[cfg(windows)]
pub fn open(step: &str, kind: &str) -> Result<(), String> {
    use std::os::windows::process::CommandExt;
    let arguments = arguments(step, kind)?.join(" ");
    let program = program()?.display().to_string().replace('\'', "''");
    Command::new("powershell.exe")
        .args(["-NoLogo", "-NoProfile", "-NoExit", "-Command", &format!("& '{program}' {arguments}")])
        .creation_flags(0x0000_0010) // a console of its own
        .spawn()
        .map(|_| ())
        .map_err(|_| "A terminal couldn't be opened.".into())
}

#[cfg(not(windows))]
pub fn open(step: &str, kind: &str) -> Result<(), String> {
    let arguments = arguments(step, kind)?.join(" ");
    _ = (Command::new("true"), program()?);
    Err(format!("Run this in a terminal: harness {arguments}"))
}

/// Whether an address is one pull request or discussion on GitHub, and nothing else.
fn is_pull(url: &str) -> bool {
    let word = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b));
    let parts: Vec<&str> = url.strip_prefix("https://github.com/").unwrap_or("").split('/').collect();
    matches!(parts[..], [owner, repo, "pull" | "discussions", number] if word(owner) && word(repo) && !number.is_empty() && number.bytes().all(|b| b.is_ascii_digit()))
}

/// Show a pull request or discussion in your browser. The page can't open any other address.
pub fn open_pull(url: &str) -> Result<(), String> {
    if !is_pull(url) {
        return Err("That isn't a pull request or discussion on GitHub.".into());
    }
    let program = if cfg!(windows) {
        "explorer.exe"
    } else if cfg!(target_os = "macos") {
        "open"
    } else {
        "xdg-open"
    };
    Command::new(program)
        .arg(url)
        .spawn()
        .map(|_| ())
        .map_err(|_| "Your browser couldn't be opened.".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_fixed_steps_are_allowed() {
        assert_eq!(arguments("sign-in", "agy").unwrap(), ["sign-in", "agy"]);
        for (step, kind) in [("run", "claude"), ("box", "claude"), ("sign-in", "local"), ("sign-in", "claude; calc")] {
            assert!(arguments(step, kind).is_err(), "{step} {kind}");
        }
    }
    #[test]
    fn only_a_pull_request_or_discussion_can_be_opened() {
        assert!(is_pull("https://github.com/OranjSvensk/ezhx/pull/12"));
        assert!(is_pull("https://github.com/OranjSvensk/ezhx/discussions/3"));
        for bad in [
            "https://github.com/a/b/pull/12/files",
            "https://github.com/a/b/pull/x",
            "https://github.com/a/b/issues/1",
            "https://github.com.evil.example/a/b/pull/1",
            "http://github.com/a/b/pull/1",
            "https://github.com/a/b&calc/pull/1",
            "file:///C:/Windows/System32/calc.exe",
            "",
        ] {
            assert!(!is_pull(bad), "{bad}");
        }
    }
}
