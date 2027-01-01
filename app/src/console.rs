// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0

//! Opens a real terminal for steps that need you, such as signing in. The page
//! picks from fixed choices and can't send a command of its own.

use std::process::Command;

#[cfg(windows)]
use crate::engine::program;

/// The harness arguments for a step, or why it isn't allowed.
fn arguments(step: &str, kind: &str) -> Result<Vec<String>, String> {
    if !matches!(kind, "claude" | "codex" | "agy") {
        return Err("That isn't something the app can open.".into());
    }
    match step {
        "sign-in" => Ok(vec!["sign-in".into(), kind.into()]),
        "sign-in-host" => Ok(vec!["sign-in".into(), kind.into(), "--no-box".into()]),
        _ => Err("That isn't something the app can open.".into()),
    }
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
    Err(format!("Run this in a terminal: ezhx {arguments}"))
}

/// Whether an address is one pull request or discussion on GitHub, and nothing else.
fn is_pull(url: &str) -> bool {
    let word = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b));
    let parts: Vec<&str> = url.strip_prefix("https://github.com/").unwrap_or("").split('/').collect();
    matches!(parts[..], [owner, repo, "pull" | "discussions", number] if word(owner) && word(repo) && !number.is_empty() && number.bytes().all(|b| b.is_ascii_digit()))
}

/// Whether an address is an ordinary https one that is safe to hand to Windows.
fn is_link(url: &str) -> bool {
    let Some(rest) = url.strip_prefix("https://") else { return false };
    let host = rest.split(['/', '?', '#']).next().unwrap_or("");
    let name = host.split_once(':').map_or(host, |(name, port)| {
        if !port.is_empty() && port.len() <= 5 && port.bytes().all(|b| b.is_ascii_digit()) {
            name
        } else {
            ""
        }
    });
    url.len() <= 2000
        && !name.is_empty()
        && name.bytes().all(|b| b.is_ascii_alphanumeric() || b"-.".contains(&b))
        && url.bytes().all(|b| b.is_ascii_graphic() && !b"\"'<>`^|\\{}".contains(&b))
}

fn show(url: &str) -> Result<(), String> {
    // On Windows, explorer.exe would split an address at its commas.
    let (program, first): (&str, &[&str]) = if cfg!(windows) {
        ("rundll32.exe", &["url.dll,FileProtocolHandler"])
    } else if cfg!(target_os = "macos") {
        ("open", &[])
    } else {
        ("xdg-open", &[])
    };
    Command::new(program)
        .args(first)
        .arg(url)
        .spawn()
        .map(|_| ())
        .map_err(|_| "Your browser couldn't be opened.".into())
}

/// Show a pull request or discussion in your browser.
pub fn open_pull(url: &str) -> Result<(), String> {
    if !is_pull(url) {
        return Err("That isn't a pull request or discussion on GitHub.".into());
    }
    show(url)
}

/// Show a link from a conversation, after the page has shown you where it goes.
pub fn open_link(url: &str) -> Result<(), String> {
    if !is_link(url) {
        return Err("That address can't be opened.".into());
    }
    show(url)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_fixed_steps_are_allowed() {
        assert_eq!(arguments("sign-in", "agy").unwrap(), vec!["sign-in", "agy"]);
        assert_eq!(arguments("sign-in-host", "codex").unwrap(), vec!["sign-in", "codex", "--no-box"]);
        for (step, kind) in [
            ("run", "claude"),
            ("box", "claude"),
            ("sign-in", "local"),
            ("sign-in", "claude; calc"),
            ("sign-in-host", "local"),
        ] {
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

    #[test]
    fn only_plain_https_links_can_be_opened() {
        for good in ["https://a.example", "https://a.example:8443/x,y?q=1&r=%20#top"] {
            assert!(is_link(good), "{good}");
        }
        let long = format!("https://a.example/{}", "x".repeat(2000));
        for bad in [
            "http://a.example",
            "file:///C:/Windows/System32/calc.exe",
            "https://",
            "https://user@evil.example",
            "https://a.example:99999999/",
            "https://a.example/a b",
            "https://a.example/\" calc",
            "https://a.example/\u{202e}x",
            "javascript:alert(1)",
            "https:\\\\server\\share",
            "",
            &long,
        ] {
            assert!(!is_link(bad), "{bad}");
        }
    }
}
