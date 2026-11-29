# example use-case for adopting the aws-build-machine framework (needs a new name)

AWS user wants to set this up.
AWS user creates a new AWS account as the [framework admin account]
The [framework admin account] is the one allowed to change overall budgets and shuts down enviroments and reports actual costs and sets the root constraints for aws infra (only in australia, no ai, etc).
We have a policy that we create in the [framework admin account] that has the correct permissions to set everything up, we give the AWS user a script to run to create that policy and apply it and to create the admin credentials

`aws-build-machine-framework init --accountid kieronstestaccount`
this creates the policies and the admin account and role within that aws account and sets up the budgets etc, prompting the user for defaults or restrictions. it creates alerts and jobs to stop costs

once done
`aws-build-machine-framework add --environmentname spellboundrunners --dailybudget 10`
this creates a new account with monitoring and any other tin we want, ensuring that the admin account is monitoring this new account and can shut it down, create any policies necessary. it uses the new admin role to set everything up including creating runner policies and runner accounts that cant do very much

`aws-build-machine-framework delete --environmentname spellboundrunners`
tears down the environment, possibly does backups, gives warnings

All this could be in one account, please advise on a well architected route.