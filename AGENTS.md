# Instructions for LLM agents

## Deploying

A push to `master` that changes the program deploys it: `.github/workflows/deploy.yml` builds the image on GitHub,
pushes it to `ghcr.io/seeker14491/distance-db-populator` tagged with the first 7 characters of the commit, and tells CapRover
to run it. **So only push when the user wants to deploy**, and follow the deploy to its end:

```
gh run list --workflow deploy.yml --limit 3
gh run watch <run ID> --exit-status
```

Don't build images on the server, which has little memory. Don't change apps with `docker service update` either: CapRover
doesn't know about that, and undoes it on the next deploy.

A successful run only means that CapRover started the new version. Check that it keeps running, and that the image is the
one that was deployed:

```
ssh caprover 'docker service ps srv-captain--distance-db-populator --no-trunc --format "{{.Image}} {{.CurrentState}} {{.Error}}" | head -3'
ssh caprover 'docker service logs srv-captain--distance-db-populator --since 10m 2>&1 | tail -50'
```

A deploy stops a run of the populator that's in progress. That's safe, since a run stores everything in one transaction, and
a new one starts right away. When it's done, `last_updated` in the `metadata` table is newer than the deploy.

To go back to an earlier version, deploy its image again. That doesn't revert the commit, so the next push deploys it again:

```
gh workflow run deploy.yml -f image_tag=<first 7 characters of the commit>
```

### Migrations

Migrations aren't run by the deploy. Ask the user before running one, and read the comment at its top first: it says what has
to be stopped, and whether it goes before or after the deploy. To run one on the live database:

```
ssh caprover 'docker exec -i $(docker ps -qf "name=srv-captain--distance-db\.") psql -U postgres -v ON_ERROR_STOP=1' < migrations/<file>
```

Which ones have been run isn't recorded anywhere, so look at the live schema (`psql -c '\d <table>'`, in the same way).

If the populator has to be stopped, scale it to 0 before the migration. The deploy starts it again:

```
ssh caprover 'docker service scale srv-captain--distance-db-populator=0'
```

### Changes to DistanceSteamDataServer

The populator uses the client library in the [DistanceSteamDataServer](https://github.com/Seeker14491/DistanceSteamDataServer)
repository. If a change needs both, deploy the server first, then run `cargo update -p distance-steam-data-client` here and
push that.
