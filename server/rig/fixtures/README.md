# Test fixtures and their sources

- `cmu_35_01_30fps.bvh`: CMU Graphics Lab Motion Capture Database, trial 35_01 (resampled to 30 fps). "The data used in
  this project was obtained from mocap.cs.cmu.edu. The database was created with funding from NSF EIA-0196217." Free
  to use, as the release states.
- `bandai_walk_feminine_019_trim.bvh`: 2 s (frames 60–119) of `dataset-2_walk_feminine_019.bvh` from the Bandai Namco
  Research Motion Dataset (Bandai Namco Research Inc.), CC BY-NC 4.0
  (github.com/BandaiNamcoResearchInc/Bandai-Namco-Research-Motiondataset). Changed: trimmed. Non-commercial use only.
- `100style_strutting_fw_trim.bvh`: 2 s (every second frame from frame 600) of `100STYLE/Strutting/Strutting_FW.bvh` from
  100STYLE (Ian Mason, Sebastian Starke, Taku Komura, 2022), CC BY 4.0 (zenodo.org/records/8127870). Changed: trimmed,
  resampled to 30 fps.
- `performer_rest.json`: the Performer's game_engine skeleton at rest (MPFB, made here).
- `act_catwalk_smile.json`: a performance take made here (deploy/motion.sh --act).
