//! Actual RISC Zero receipt verification. Development receipts are always refused.
use hex::FromHex;
use risc0_zkvm::{sha::Digest, InnerReceipt, Receipt};
use serde::Deserialize;
use serde_json::json;
use std::io::{self, Read};
use unimem_effect_core::Statement;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Verification {
    receipt: Receipt,
    #[serde(default)]
    image_id: Option<String>,
    expected_challenge: String,
    expected_statement: Statement,
}
fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    a.len() == b.len()
        && a.iter()
            .zip(b.iter())
            .fold(0u8, |acc, (left, right)| acc | (left ^ right))
            == 0
}
fn pinned_image_id() -> Result<Option<Digest>, String> {
    #[cfg(feature = "prove")]
    {
        Ok(Some(Digest::from(
            unimem_effect_methods::UNIMEM_EFFECT_GUEST_ID,
        )))
    }
    #[cfg(not(feature = "prove"))]
    {
        match option_env!("UNIMEM_EFFECT_GUEST_ID") {
            Some(hex_id) => Digest::from_hex(hex_id)
                .map(Some)
                .map_err(|_| "invalid build-time UNIMEM_EFFECT_GUEST_ID".to_string()),
            None => Ok(None),
        }
    }
}
fn resolve_verification_image(
    pinned: Option<Digest>,
    supplied: Option<&str>,
) -> Result<Digest, String> {
    if let Some(expected) = pinned {
        if let Some(raw) = supplied {
            let parsed =
                Digest::from_hex(raw).map_err(|_| "invalid guest image_id hex".to_string())?;
            if !constant_time_eq(expected.as_bytes(), parsed.as_bytes()) {
                return Err("receipt image_id does not match the pinned guest image_id".into());
            }
        }
        return Ok(expected);
    }
    let raw = supplied.ok_or_else(|| "missing guest image_id".to_string())?;
    Digest::from_hex(raw).map_err(|_| "invalid guest image_id hex".to_string())
}
fn verify_receipt(receipt: &Receipt, image: Digest) -> Result<Statement, String> {
    if matches!(&receipt.inner, InnerReceipt::Fake(_)) {
        return Err("development receipts are not accepted".into());
    }
    if !matches!(
        &receipt.inner,
        InnerReceipt::Succinct(_) | InnerReceipt::Groth16(_)
    ) {
        return Err("private effect profile requires a succinct or Groth16 receipt".into());
    }
    receipt
        .verify(image)
        .map_err(|_| "RISC Zero cryptographic receipt verification failed")?;
    receipt
        .journal
        .decode()
        .map_err(|_| "invalid typed statement journal".into())
}
fn main() -> Result<(), Box<dyn std::error::Error>> {
    let action = std::env::args()
        .nth(1)
        .ok_or("expected describe, prove or verify")?;
    if action == "describe" {
        let image = pinned_image_id()
            .map_err(io::Error::other)?
            .map(|digest| digest.to_string());
        println!(
            "{}",
            json!({"schema":"unimem.risc0-backend.v1", "sdk":"3.0.6", "image_id":image,
                             "proving":cfg!(feature="prove"), "development_receipts":false})
        );
        return Ok(());
    }
    let mut input = Vec::new();
    io::stdin()
        .take(16 * 1024 * 1024 + 1)
        .read_to_end(&mut input)?;
    if input.len() > 16 * 1024 * 1024 {
        return Err("proof request exceeds 16 MiB".into());
    }
    match action.as_str() {
        "verify" => {
            let request: Verification = serde_json::from_slice(&input)?;
            let pinned = pinned_image_id().map_err(io::Error::other)?;
            let image = resolve_verification_image(pinned, request.image_id.as_deref())
                .map_err(io::Error::other)?;
            let statement = verify_receipt(&request.receipt, image).map_err(io::Error::other)?;
            if statement != request.expected_statement
                || statement.challenge_hash != request.expected_challenge
            {
                return Err(
                    "receipt statement does not match the externally pinned challenge".into(),
                );
            }
            println!(
                "{}",
                json!({"verified":true,"statement":statement,"image_id":image.to_string()})
            );
        }
        "prove" => {
            #[cfg(feature = "prove")]
            {
                use risc0_zkvm::{default_prover, ExecutorEnv, ProverOpts};
                use unimem_effect_core::Witness;
                // No remote proving service and no developer-mode receipts.
                std::env::set_var("RISC0_PROVER", "local");
                std::env::remove_var("RISC0_DEV_MODE");
                let witness: Witness = serde_json::from_slice(&input)?;
                let env = ExecutorEnv::builder().write(&witness)?.build()?;
                let result = default_prover().prove_with_opts(
                    env,
                    unimem_effect_methods::UNIMEM_EFFECT_GUEST_ELF,
                    &ProverOpts::succinct(),
                )?;
                let image = Digest::from(unimem_effect_methods::UNIMEM_EFFECT_GUEST_ID);
                let statement = verify_receipt(&result.receipt, image).map_err(io::Error::other)?;
                println!(
                    "{}",
                    json!({"backend":"risc0","receipt":result.receipt,
                    "statement":statement,"image_id":image.to_string(),"private_rows":true})
                );
            }
            #[cfg(not(feature = "prove"))]
            return Err(
                "RISC Zero proving toolchain is absent; rebuild with --features prove".into(),
            );
        }
        _ => return Err("unknown proof action".into()),
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn developer_receipt_is_refused_independently_of_environment_flags() {
        let image = Digest::from([0u32; 8]);
        let claim = risc0_zkvm::ReceiptClaim::ok(image, vec![]);
        let fake = risc0_zkvm::FakeReceipt::new(claim);
        let receipt = Receipt::new(InnerReceipt::Fake(fake), vec![]);
        assert!(verify_receipt(&receipt, image)
            .unwrap_err()
            .contains("development"));
    }

    #[test]
    fn pinned_image_id_rejects_mismatched_request_image_id() {
        let pinned = Digest::from([1u32; 8]);
        let matching = pinned.to_string();
        let other = Digest::from([2u32; 8]).to_string();
        assert_eq!(
            resolve_verification_image(Some(pinned), Some(&matching)).unwrap(),
            pinned
        );
        assert_eq!(
            resolve_verification_image(Some(pinned), None).unwrap(),
            pinned
        );
        let err = resolve_verification_image(Some(pinned), Some(&other)).unwrap_err();
        assert!(err.contains("pinned guest image_id"));
    }
}
