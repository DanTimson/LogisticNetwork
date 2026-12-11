# Logistics contest · laptop run

For the later two-worker experiments, validated portfolios, replay instructions and authorship notes, see [EXPERIMENTS.md](EXPERIMENTS.md). The instructions below describe the preserved legacy solver.

Use Ubuntu 24.04 in WSL, preferably under your Linux home directory. The archive includes the data, course validator and packer, the original pilot, and a completed first round. Run from this directory. Python 3.12, venv and g++ are needed for a full replay.

```bash
bash setup.sh
bash run.sh --workers 2 --rounds 10 --minutes 30
```

For a detached terminal run use this instead of the second command:

```bash
nohup bash run.sh --workers 2 --rounds 10 --minutes 30 >> run.log 2>&1 </dev/null &
echo $!
```

Keep Windows awake and WSL running. Use `tail -5 run.log` for the latest summary. The runner prints at launch, every 30 minutes and on completion. An exception ends the run with a traceback. For a local Codex session use CODEX_TASK.md as the task. Model and reasoning effort are selected in the Codex client. The numerical search runs entirely on CPU.

## Control and recovery

* Stop cleanly with `touch work/STOP`. Workers finish their current MILP and the driver exports. Remove that marker with `rm -f work/STOP` before restarting. After an interruption repeat the original command. A lock prevents overlapping writers to the same output directory.
* Each network has an atomic checkpoint in work/state. The round target is cumulative. Increasing 10 to 20 adds ten rounds after a completed ten-round run. A single joint solve has a one-node branch-and-bound budget. Root processing can take variable time.
* At every summary the driver validates and exports work/solutions, work/summary.csv and work/submission.py. After stopping, `bash run.sh --export` refreshes these from checkpoints. Check the score with `python3 contest/score.py -s work/solutions`. Only the packed Python file goes to Contest. Save the matching summary and source tree before further experiments.
* To reproduce from raw inputs, stop the run and use `bash replay.sh work/summary.csv`. This builds the C++ pilot, regenerates its initial solutions, applies the recorded number of steps for every instance and scores the result under replay/. Move an old replay directory aside first. Compare with the submitted score and record hardware and elapsed time. The course allows a 0.5% score difference. Compiler, library and CPU differences can affect the search.
* For a fresh optimization starting from the pilot use `bash run.sh --out experiment --rounds 1`. Copy the whole project before changing an algorithm that produced a submission.

## Search

One round gives each A network one step, each B network two, and each C network five, for 98 joint solves. Two independent workers use one HiGHS thread each. The 30-minute summary interval has no bearing on the search budget. Seeds depend on the step index, so scheduling the networks differently preserves their individual search sequence.

Each step selects up to 140 requests around a rotating origin or destination, adds requests sharing costly links and fills the remaining slots in seeded random order. All outside shipments stay fixed. For the selected requests, the model includes their current paths, direct transport, one-transfer paths chosen by cost, residual capacity or random sampling, and selected two-transfer paths. Truck variables count extra trips beyond those paid for by fixed traffic. The model credits unused space in those trucks. Flow variables are continuous. Each request must be fully routed and transit must fit each warehouse's remaining capacity. HiGHS starts from the incumbent. The official evaluator checks the resulting network and only strict improvements replace the incumbent.

The summary reports search time summed over completed steps for each network, excluding initial pilot generation and periodic exports. Checkpoint histories retain each step's time and incumbent cost. The pilot README and logs describe its separate cost. This is an experimental run package. Prepare the final course report from the actual winning configuration.

## Attribution

The included corpus is by V. Kovaleva and A. Ponomarenko, [Zenodo 10.5281/zenodo.20372456](https://doi.org/10.5281/zenodo.20372456), CC BY 4.0. The official scripts, references and rules are from the [course repository at be9c47c](https://github.com/aponom84/Network-Analysis-Course/tree/be9c47c29f69b51539fbfe42598a66ed055cbfb1/2027/optimal-logistic-network-contest). The independent solver uses the course data and scoring tools. See pilot/README.md for the original experiment.

## First round measurement

The official local scorer accepted all 50 files. The total rose from 89.17122 to 90.49756. Group means were 0.95651, 0.85868 and 0.89973. Costs fell on 19 A, 20 B and all 7 C networks. Two workers took about 3 minutes 26 seconds after initial export on the test host, including some overlap with replay testing. Summed step time was 402.68 seconds. One step on each of 10_nodes_1, 30_nodes_2 and 150_nodes_3 matched the original first-step cost when regenerated from raw inputs. Full first-round replay remains to be checked. The supplied work directory starts at 98 completed steps.
