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
}
