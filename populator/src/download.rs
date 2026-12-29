//! Downloading many things from Steam, without sending it more requests than it answers.

use futures::{StreamExt, stream};
use std::fmt::Display;
use std::pin::pin;
use std::time::Duration;
use tokio::time::{self, MissedTickBehavior};
use tracing::{Level as TracingLevel, event};

/// How many downloads can be in progress at the same time.
const MAX_CONCURRENT_DOWNLOADS: usize = 4;

/// The shortest time between the starts of two downloads.
///
/// When it gets more than about 10 leaderboard downloads a second, Steam leaves some of them unanswered,
/// and they fail after a timeout.
const DOWNLOAD_INTERVAL: Duration = Duration::from_millis(125);

/// How long to wait before each retry of the failed downloads. Restarting the server that the downloads go
/// through takes a few seconds.
const RETRY_DELAYS: [Duration; 3] = [
    Duration::from_secs(5),
    Duration::from_secs(30),
    Duration::from_secs(60),
];

/// Calls `download` on each of the `items`, and retries the ones that fail.
///
/// Returns the items that were downloaded with their results, and the ones that failed every time with
/// their last errors. Neither are in the original order.
pub async fn download_all<I, T, E: Display>(
    items: Vec<I>,
    download: impl AsyncFn(&I) -> Result<T, E>,
) -> (Vec<(I, T)>, Vec<(I, E)>) {
    let (mut downloaded, mut failed) = download_once(items, &download).await;

    // The failed downloads are retried together, so that the waiting doesn't add up when there are many
    for delay in RETRY_DELAYS {
        let Some((_, last_error)) = failed.last() else {
            break;
        };
        event!(
            TracingLevel::WARN,
            "{} downloads failed and will be retried in {} seconds; the last error was: {last_error}",
            failed.len(),
            delay.as_secs()
        );
        time::sleep(delay).await;

        let items = failed.into_iter().map(|(item, _error)| item).collect();
        let (newly_downloaded, still_failed) = download_once(items, &download).await;
        downloaded.extend(newly_downloaded);
        failed = still_failed;
    }

    (downloaded, failed)
}

async fn download_once<I, T, E>(
    items: Vec<I>,
    download: &impl AsyncFn(&I) -> Result<T, E>,
) -> (Vec<(I, T)>, Vec<(I, E)>) {
    let mut interval = time::interval(DOWNLOAD_INTERVAL);
    interval.set_missed_tick_behavior(MissedTickBehavior::Delay);
    let ticks = stream::unfold(interval, |mut interval| async {
        interval.tick().await;
        Some(((), interval))
    });

    let results = stream::iter(items)
        .zip(ticks)
        .map(|(item, ())| async {
            let result = download(&item).await;
            (item, result)
        })
        .buffer_unordered(MAX_CONCURRENT_DOWNLOADS);
    let mut results = pin!(results);

    let mut downloaded = Vec::new();
    let mut failed = Vec::new();
    while let Some((item, result)) = results.next().await {
        match result {
            Ok(value) => downloaded.push((item, value)),
            Err(error) => failed.push((item, error)),
        }
    }

    (downloaded, failed)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::{Cell, RefCell};
    use tokio::time::Instant;

    // The clock is paused in these tests, and skips ahead whenever everything is waiting for it

    #[tokio::test(start_paused = true)]
    async fn failed_downloads_are_retried() {
        let attempts = RefCell::new(vec![0; 10]);
        let (mut downloaded, failed) = download_all((0..10).collect(), async |&i: &usize| {
            attempts.borrow_mut()[i] += 1;
            // 3 fails once and 7 fails twice
            match (i, attempts.borrow()[i]) {
                (3, 1) | (7, 1..=2) => Err("no answer"),
                _ => Ok(i * 10),
            }
        })
        .await;

        downloaded.sort_unstable();
        assert_eq!(downloaded, (0..10).map(|i| (i, i * 10)).collect::<Vec<_>>());
        assert_eq!(failed, []);
        // The ones that succeeded aren't downloaded again
        assert_eq!(*attempts.borrow(), [1, 1, 1, 2, 1, 1, 1, 3, 1, 1]);
    }

    #[tokio::test(start_paused = true)]
    async fn gives_up_on_downloads_that_keep_failing() {
        let start = Instant::now();
        let attempts = Cell::new(0);
        let (downloaded, failed) = download_all(vec!["good", "bad"], async |&item: &&str| {
            if item == "good" {
                return Ok(());
            }
            attempts.set(attempts.get() + 1);
            Err(format!("error {}", attempts.get()))
        })
        .await;

        assert_eq!(downloaded, [("good", ())]);
        assert_eq!(failed, [("bad", "error 4".to_owned())]);
        assert!(start.elapsed() < Duration::from_secs(100));
    }

    #[tokio::test(start_paused = true)]
    async fn many_failures_wait_together() {
        let start = Instant::now();
        let (downloaded, failed) = download_all((0..80).collect(), async |_: &i32| {
            // Everything fails for the first 20 seconds
            if start.elapsed() < Duration::from_secs(20) {
                Err("connection refused")
            } else {
                Ok(())
            }
        })
        .await;

        assert_eq!((downloaded.len(), failed.len()), (80, 0));
        assert!(start.elapsed() < Duration::from_secs(70));
    }

    #[tokio::test(start_paused = true)]
    async fn downloads_are_limited() {
        for download_time in [0, 100, 300, 2000].map(Duration::from_millis) {
            let starts = RefCell::new(Vec::new());
            let in_progress = Cell::new(0);
            download_all((0..50).collect(), async |_: &i32| {
                starts.borrow_mut().push(Instant::now());
                in_progress.set(in_progress.get() + 1);
                assert!(in_progress.get() <= MAX_CONCURRENT_DOWNLOADS);
                // All downloads take long for a while, which must not be followed by a burst
                let is_slow = (10..14).contains(&starts.borrow().len());
                time::sleep(download_time * if is_slow { 20 } else { 1 }).await;
                in_progress.set(in_progress.get() - 1);
                Ok::<_, &str>(())
            })
            .await;

            let starts = starts.into_inner();
            assert_eq!(starts.len(), 50);
            assert!(starts.windows(2).all(|w| w[1] - w[0] >= DOWNLOAD_INTERVAL));
        }
    }
}
