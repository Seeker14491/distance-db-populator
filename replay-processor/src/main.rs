//! Fills the `replay_files` table with the URLs that the replays of the top times (or scores) of each
//! leaderboard can be downloaded from.
//!
//! Runs forever, looking up one replay at a time: the populator stores Steam's ID of each entry's
//! replay, and this gets the file's details from Steam, through DistanceSteamDataServer. The
//! replays themselves aren't downloaded. A file's URL doesn't change, so each replay is only looked
//! up once, unless that fails. An entry with a new replay has a new ID.

#![warn(
    rust_2018_idioms,
    deprecated_in_future,
    macro_use_extern_crate,
    missing_debug_implementations,
    unused_qualifications
)]

use anyhow::{Context, Error, Result, ensure};
use distance_steam_data_client::{Client as GrpcClient, UgcDetailsResponse};
use futures::FutureExt;
use std::env;
use std::time::Duration;
use tokio::time;
use tokio_postgres::Statement;
use tracing::{info, warn};

/// How many replays to get from the database at a time. Finding the ones to look up goes through
/// every leaderboard, so it isn't done for each replay.
const BATCH_SIZE: i64 = 500;

/// How long a lookup may take.
const LOOKUP_TIMEOUT: Duration = Duration::from_secs(60);

/// How long to wait before looking up a replay again that Steam doesn't have.
const NOT_FOUND_RETRY_INTERVAL: &str = "1 day";

/// How long to wait before looking up a replay again after another failure.
const FAILED_RETRY_INTERVAL: &str = "1 hour";

/// After this many failures in a row, the problem likely isn't with the replays, so the processor
/// pauses rather than failing the rest too.
const MAX_CONSECUTIVE_FAILURES: u32 = 5;

#[derive(Debug)]
struct Config {
    /// Look up the replays of the entries with at most this rank. Tied entries have the same rank,
    /// so a leaderboard can have more of them than this.
    max_rank: i32,
    /// Look up at most this many replays for each leaderboard, in case it has a lot of ties.
    max_per_leaderboard: i64,
    /// Pause between lookups.
    delay: Duration,
    /// Pause when no replay needs to be looked up, or when lookups keep failing.
    idle_delay: Duration,
}

impl Config {
    fn from_env() -> Result<Self> {
        Ok(Config {
            max_rank: env_u64("REPLAY_PROCESSOR_MAX_RANK", 10)?
                .try_into()
                .context("`REPLAY_PROCESSOR_MAX_RANK` is too large")?,
            max_per_leaderboard: env_u64("REPLAY_PROCESSOR_MAX_PER_LEADERBOARD", 100)?
                .try_into()
                .context("`REPLAY_PROCESSOR_MAX_PER_LEADERBOARD` is too large")?,
            delay: Duration::from_millis(env_u64("REPLAY_PROCESSOR_DELAY_MS", 100)?),
            idle_delay: Duration::from_secs(env_u64("REPLAY_PROCESSOR_IDLE_SECS", 600)?),
        })
    }
}

fn env_u64(name: &str, default: u64) -> Result<u64> {
    match env::var(name) {
        Ok(s) => s
            .parse()
            .with_context(|| format!("`{name}` must be a whole number")),
        Err(env::VarError::NotPresent) => Ok(default),
        Err(e) => Err(Error::new(e).context(format!("invalid `{name}`"))),
    }
}

#[derive(Debug)]
enum Outcome {
    Found(UgcDetailsResponse),
    NotFound,
    Failed(Error),
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    color_backtrace::install();
    tracing_subscriber::fmt::init();
    dotenv::dotenv().ok();

    let config = Config::from_env()?;

    let grpc_server_address = env::var("GRPC_SERVER_ADDRESS")
        .context("The environment variable `GRPC_SERVER_ADDRESS` must be set.")?;
    let steam = GrpcClient::connect(&grpc_server_address)
        .await
        .context("couldn't connect to the Distance gRPC server")?;

    let db = establish_connection().await?;
    let statements = Statements::prepare(&db)
        .await
        .context("couldn't prepare statements (has the `replay_files` table been created?)")?;

    info!(
        "Looking up the replays with a rank of at most {} (up to {} per leaderboard)",
        config.max_rank, config.max_per_leaderboard
    );
    let mut idle = false;
    loop {
        let batch = statements.next_batch(&db, &config).await?;
        if batch.is_empty() {
            if !idle {
                info!("No replays need to be looked up");
                idle = true;
            }
            time::sleep(config.idle_delay).await;
            continue;
        }
        idle = false;

        if !process_batch(&steam, &db, &statements, &config, &batch).await? {
            warn!(
                "{MAX_CONSECUTIVE_FAILURES} lookups failed in a row; pausing for {} seconds",
                config.idle_delay.as_secs()
            );
            time::sleep(config.idle_delay).await;
        }
    }
}

/// Looks up the given replays and stores the results. Returns whether it got through all of them,
/// rather than stopping since lookups kept failing.
async fn process_batch(
    steam: &GrpcClient,
    db: &tokio_postgres::Client,
    statements: &Statements,
    config: &Config,
    batch: &[String],
) -> Result<bool> {
    let mut found = 0;
    let mut consecutive_failures = 0;
    for ugc_id in batch {
        let outcome = look_up(steam, ugc_id).await;
        statements.store(db, ugc_id, &outcome).await?;

        match outcome {
            Outcome::Found(_) => {
                found += 1;
                consecutive_failures = 0;
            }
            Outcome::NotFound => {
                warn!("replay {ugc_id}: not found on Steam");
                consecutive_failures = 0;
            }
            Outcome::Failed(error) => {
                warn!("replay {ugc_id}: lookup failed: {error:#}");
                consecutive_failures += 1;
                if consecutive_failures == MAX_CONSECUTIVE_FAILURES {
                    return Ok(false);
                }
            }
        }

        time::sleep(config.delay).await;
    }
    info!("Found {found} of {} replays", batch.len());

    Ok(true)
}

async fn look_up(steam: &GrpcClient, ugc_id: &str) -> Outcome {
    let result = async {
        let ugc_id = ugc_id.parse().context("invalid UGC ID")?;
        let details = time::timeout(LOOKUP_TIMEOUT, steam.ugc_details(ugc_id))
            .await
            .context("timed out")??;
        if let Some(details) = &details {
            ensure!(!details.url.is_empty(), "Steam gave no URL");
        }

        Ok(details)
    }
    .await;

    match result {
        Ok(Some(details)) => Outcome::Found(details),
        Ok(None) => Outcome::NotFound,
        Err(error) => Outcome::Failed(error),
    }
}

async fn establish_connection() -> Result<tokio_postgres::Client> {
    let database_url =
        env::var("DATABASE_URL").context("Environment variable DATABASE_URL is not set")?;

    let (client, connection) =
        tokio_postgres::connect(&database_url, tokio_postgres::NoTls).await?;

    // If the connection fails, queries fail and the process exits.
    tokio::spawn(connection.map(|r| {
        if let Err(e) = r {
            warn!("database connection error: {e}");
        }
    }));

    Ok(client)
}

#[derive(Debug)]
struct Statements {
    next_batch: Statement,
    store_found: Statement,
    store_not_found: Statement,
    store_failed: Statement,
}

impl Statements {
    async fn prepare(db: &tokio_postgres::Client) -> Result<Self> {
        // If a leaderboard has more replays than the limit, ties are broken by Steam ID, so that
        // it's always the same ones that are left out. Levels can share a leaderboard, so a replay
        // can be in several. New replays go first, starting with the best of each leaderboard, and
        // retries last.
        let entries = ["sprint", "challenge", "stunt"]
            .map(|mode| {
                format!(
                    "SELECT replay_ugc_id AS ugc_id,
                            rank,
                            row_number() OVER (PARTITION BY level_id ORDER BY rank, steam_id) AS n
                       FROM {mode}_leaderboard_entries
                      WHERE rank <= $1
                        AND replay_ugc_id IS NOT NULL"
                )
            })
            .join(" UNION ALL ");
        let next_batch = db
            .prepare(&format!(
                "SELECT r.ugc_id
                   FROM (SELECT ugc_id, min(rank) AS rank
                           FROM ({entries}) e
                          WHERE n <= $2
                          GROUP BY ugc_id) r
                        LEFT JOIN replay_files f ON f.ugc_id = r.ugc_id
                  WHERE f.ugc_id IS NULL
                     OR f.retry_at <= now()
                  ORDER BY f.ugc_id IS NOT NULL, r.rank, r.ugc_id
                  LIMIT $3"
            ))
            .await?;

        let store_found = db
            .prepare(
                "INSERT INTO replay_files (ugc_id, url, file_name, file_size, looked_up_at)
                 VALUES ($1, $2, $3, $4, now())
                 ON CONFLICT (ugc_id) DO UPDATE
                 SET url = EXCLUDED.url,
                     file_name = EXCLUDED.file_name,
                     file_size = EXCLUDED.file_size,
                     looked_up_at = EXCLUDED.looked_up_at,
                     error = NULL,
                     retry_at = NULL",
            )
            .await?;

        // Only replays without a URL are looked up, so there's no earlier data to keep or clear.
        let store_error = |retry_interval| {
            format!(
                "INSERT INTO replay_files (ugc_id, looked_up_at, error, retry_at)
                 VALUES ($1, now(), $2, now() + interval '{retry_interval}')
                 ON CONFLICT (ugc_id) DO UPDATE
                 SET looked_up_at = EXCLUDED.looked_up_at,
                     error = EXCLUDED.error,
                     retry_at = EXCLUDED.retry_at"
            )
        };
        let store_not_found = db.prepare(&store_error(NOT_FOUND_RETRY_INTERVAL)).await?;
        let store_failed = db.prepare(&store_error(FAILED_RETRY_INTERVAL)).await?;

        Ok(Statements {
            next_batch,
            store_found,
            store_not_found,
            store_failed,
        })
    }

    async fn next_batch(
        &self,
        db: &tokio_postgres::Client,
        config: &Config,
    ) -> Result<Vec<String>> {
        let rows = db
            .query(
                &self.next_batch,
                &[&config.max_rank, &config.max_per_leaderboard, &BATCH_SIZE],
            )
            .await?;

        Ok(rows.iter().map(|row| row.get(0)).collect())
    }

    async fn store(
        &self,
        db: &tokio_postgres::Client,
        ugc_id: &str,
        outcome: &Outcome,
    ) -> Result<()> {
        match outcome {
            Outcome::Found(details) => {
                let file_size = i64::from(details.file_size);
                db.execute(
                    &self.store_found,
                    &[&ugc_id, &details.url, &details.file_name, &file_size],
                )
                .await?;
            }
            Outcome::NotFound => {
                db.execute(&self.store_not_found, &[&ugc_id, &"not found on Steam"])
                    .await?;
            }
            // The database is public, and the error can have the address of the gRPC server, so it's
            // only logged.
            Outcome::Failed(_) => {
                db.execute(&self.store_failed, &[&ugc_id, &"lookup failed"])
                    .await?;
            }
        }

        Ok(())
    }
}
